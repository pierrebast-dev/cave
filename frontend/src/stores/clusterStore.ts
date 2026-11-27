import { create } from "zustand";

import { api } from "../api/client";
import {
  applyAddMembers,
  applyRemoveMembers,
  nextClusterColor,
  normalizeClusterColor,
} from "../lib/clusters";
import type { Cluster, ClusterUpdate } from "../types/cluster";

/** Dialogs driven from the sidebar, dock, ⌘K and the context menu. */
export type ClusterDialog =
  | { kind: "create"; entityIds: string[] }
  | { kind: "rename"; clusterId: string }
  | { kind: "delete"; clusterId: string }
  | null;

interface ClusterState {
  projectId: string | null;
  clusters: Cluster[];
  loading: boolean;
  error: string | null;
  dialog: ClusterDialog;

  /** Load the investigation's clusters (called whenever a project opens). */
  load: (projectId: string) => Promise<void>;
  /** Re-read the list (membership moves between clusters happen server-side). */
  refresh: () => Promise<void>;
  reset: () => void;
  create: (name: string, entityIds: string[], color?: string) => Promise<Cluster>;
  /** Optimistic PATCH (name, colour, collapsed, notes); reverted on failure. */
  update: (clusterId: string, data: ClusterUpdate) => Promise<void>;
  rename: (clusterId: string, name: string) => Promise<void>;
  recolor: (clusterId: string, color: string) => Promise<void>;
  setCollapsed: (clusterId: string, collapsed: boolean) => Promise<void>;
  remove: (clusterId: string) => Promise<void>;
  /** Adds members, moving them out of any other cluster (optimistic). */
  addMembers: (clusterId: string, entityIds: string[]) => Promise<void>;
  removeMembers: (clusterId: string, entityIds: string[]) => Promise<void>;

  openDialog: (dialog: Exclude<ClusterDialog, null>) => void;
  closeDialog: () => void;
}

function replaceCluster(clusters: Cluster[], next: Cluster): Cluster[] {
  return clusters.map((c) => (c.id === next.id ? next : c));
}

export const useClusterStore = create<ClusterState>((set, get) => {
  /** Run an optimistic change: apply locally, call the API, revert on error. */
  const optimistic = async (
    apply: (clusters: Cluster[]) => Cluster[],
    call: (projectId: string) => Promise<Cluster | void>,
  ) => {
    const { projectId, clusters: before } = get();
    if (!projectId) throw new Error("No investigation open");
    set({ clusters: apply(before), error: null });
    try {
      const result = await call(projectId);
      // Ignore answers for a project that was closed meanwhile.
      if (result && get().projectId === projectId) {
        set((state) => ({ clusters: replaceCluster(state.clusters, result) }));
      }
    } catch (e) {
      if (get().projectId === projectId) set({ clusters: before, error: String(e) });
      throw e;
    }
  };

  return {
    projectId: null,
    clusters: [],
    loading: false,
    error: null,
    dialog: null,

    load: async (projectId) => {
      set({ projectId, loading: true, error: null, clusters: get().projectId === projectId ? get().clusters : [] });
      try {
        const clusters = await api.clusters.list(projectId);
        if (get().projectId === projectId) set({ clusters, loading: false });
      } catch (e) {
        if (get().projectId === projectId) set({ clusters: [], loading: false, error: String(e) });
      }
    },

    refresh: async () => {
      const { projectId } = get();
      if (!projectId) return;
      try {
        const clusters = await api.clusters.list(projectId);
        if (get().projectId === projectId) set({ clusters });
      } catch {
        // Keep the optimistic state; the next load reconciles.
      }
    },

    reset: () => set({ projectId: null, clusters: [], loading: false, error: null, dialog: null }),

    create: async (name, entityIds, color) => {
      const { projectId } = get();
      if (!projectId) throw new Error("No investigation open");
      const created = await api.clusters.create(projectId, {
        name: name.trim(),
        color: normalizeClusterColor(color ?? nextClusterColor(get().clusters)),
        entity_ids: entityIds,
      });
      if (get().projectId === projectId) {
        // The backend moved these entities out of their previous clusters.
        set((state) => ({
          clusters: [...applyAddMembers(state.clusters, created.id, created.entity_ids), created],
        }));
        if (entityIds.length) void get().refresh();
      }
      return created;
    },

    update: async (clusterId, data) => {
      await optimistic(
        (clusters) => {
          const patched = clusters.map((c) => (c.id === clusterId ? ({ ...c, ...data } as Cluster) : c));
          return data.entity_ids ? applyAddMembers(patched, clusterId, data.entity_ids) : patched;
        },
        (projectId) => api.clusters.update(projectId, clusterId, data),
      );
      if (data.entity_ids) await get().refresh();
    },

    rename: (clusterId, name) => get().update(clusterId, { name: name.trim() }),
    recolor: (clusterId, color) => get().update(clusterId, { color: normalizeClusterColor(color) }),
    setCollapsed: (clusterId, collapsed) => get().update(clusterId, { collapsed }),

    remove: (clusterId) =>
      optimistic(
        (clusters) => clusters.filter((c) => c.id !== clusterId),
        (projectId) => api.clusters.delete(projectId, clusterId),
      ),

    addMembers: async (clusterId, entityIds) => {
      await optimistic(
        (clusters) => applyAddMembers(clusters, clusterId, entityIds),
        (projectId) => api.clusters.addMembers(projectId, clusterId, entityIds),
      );
      // Other clusters lost these members server-side: re-read the list.
      await get().refresh();
    },

    removeMembers: (clusterId, entityIds) =>
      optimistic(
        (clusters) => applyRemoveMembers(clusters, clusterId, entityIds),
        (projectId) => api.clusters.removeMembers(projectId, clusterId, entityIds),
      ),

    openDialog: (dialog) => set({ dialog }),
    closeDialog: () => set({ dialog: null }),
  };
});
