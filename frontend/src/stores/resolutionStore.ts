import { create } from "zustand";

import { api } from "../api/client";
import { strongPairKeys } from "../lib/resolution";
import type { Match, MergeResponse } from "../types/resolution";
import { useClusterStore } from "./clusterStore";
import { useGraphStore } from "./graphStore";

/**
 * "Find matches" state (docs/STEP6-SPEC.md §3). Matches are loaded when an
 * investigation opens so strong links are drawn thicker on the graph, and
 * re-read when the dialog opens or after a merge / ignore.
 */
interface ResolutionState {
  projectId: string | null;
  matches: Match[];
  /** Pair keys of strong matches (edges between them are drawn thicker). */
  strongPairs: Set<string>;
  dismissedCount: number;
  loading: boolean;
  error: string | null;
  dialogOpen: boolean;
  /** pair_key of the match being merged / dismissed (buttons show a busy state). */
  busyPair: string | null;

  load: (projectId: string) => Promise<void>;
  refresh: () => Promise<void>;
  reset: () => void;
  setDialogOpen: (open: boolean) => void;
  dismiss: (match: Match) => Promise<void>;
  clearDismissals: () => Promise<void>;
  /** Keep `keepId`, fold the other entity of the pair into it. */
  merge: (match: Match, keepId: string) => Promise<MergeResponse>;
}

function withMatches(matches: Match[]) {
  return { matches, strongPairs: strongPairKeys(matches) };
}

export const useResolutionStore = create<ResolutionState>((set, get) => ({
  projectId: null,
  matches: [],
  strongPairs: new Set(),
  dismissedCount: 0,
  loading: false,
  error: null,
  dialogOpen: false,
  busyPair: null,

  load: async (projectId) => {
    set({ projectId, loading: true, error: null });
    try {
      const list = await api.resolution.matches(projectId);
      if (get().projectId !== projectId) return; // investigation changed meanwhile
      set({ ...withMatches(list.matches), dismissedCount: list.dismissed_count, loading: false });
    } catch (err) {
      if (get().projectId !== projectId) return;
      set({ loading: false, error: err instanceof Error ? err.message : String(err) });
    }
  },

  refresh: async () => {
    const { projectId, load } = get();
    if (projectId) await load(projectId);
  },

  reset: () =>
    set({ projectId: null, ...withMatches([]), dismissedCount: 0, loading: false, error: null, busyPair: null }),

  setDialogOpen: (dialogOpen) => {
    set({ dialogOpen });
    if (dialogOpen) void get().refresh();
  },

  dismiss: async (match) => {
    const { projectId } = get();
    if (!projectId) return;
    set({ busyPair: match.pair_key });
    try {
      await api.resolution.dismiss(projectId, match.entity_ids);
      const rest = get().matches.filter((m) => m.pair_key !== match.pair_key);
      set({ ...withMatches(rest), dismissedCount: get().dismissedCount + 1 });
    } finally {
      set({ busyPair: null });
    }
  },

  clearDismissals: async () => {
    const { projectId, refresh } = get();
    if (!projectId) return;
    await api.resolution.clearDismissals(projectId);
    await refresh();
  },

  merge: async (match, keepId) => {
    const { projectId } = get();
    if (!projectId) throw new Error("No investigation open");
    const mergeIds = match.entity_ids.filter((id) => id !== keepId);
    set({ busyPair: match.pair_key });
    try {
      const result = await api.resolution.merge(projectId, keepId, mergeIds);
      // Edges, notes and cluster membership moved server-side: re-read them.
      await Promise.all([
        useGraphStore.getState().loadGraph(projectId),
        useClusterStore.getState().refresh(),
        get().load(projectId),
      ]);
      return result;
    } finally {
      set({ busyPair: null });
    }
  },
}));
