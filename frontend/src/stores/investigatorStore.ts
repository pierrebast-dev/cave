import { create } from "zustand";
import { api } from "../api/client";
import { isRunActive } from "../lib/agentRun";
import type { AgentEventMessage, AgentRun, ScopeConfig } from "../types/agent";

/** Poll interval while a run is active (agent events are not streamed to the UI yet). */
export const RUN_POLL_INTERVAL_MS = 1500;

interface InvestigatorState {
  projectId: string | null;
  /** The run shown in the panel: the active one, else the latest finished one. */
  activeRun: AgentRun | null;
  isLoading: boolean;
  error: string | null;
  startRun: (projectId: string, prompt: string, scope: ScopeConfig, autoApprove?: boolean) => Promise<void>;
  loadActiveRun: (projectId: string) => Promise<void>;
  refreshRun: (projectId: string, runId: string) => Promise<void>;
  cancelRun: (projectId: string, runId?: string) => Promise<void>;
  retryRun: (projectId: string, runId?: string) => Promise<void>;
  approveStep: (projectId: string, runId: string, stepId: string, approveAll?: boolean) => Promise<void>;
  rejectStep: (projectId: string, runId: string, stepId: string) => Promise<void>;
  /** Hide the finished run and show the prompt again. */
  clearRun: () => void;
  handleMessage: (projectId: string, msg: AgentEventMessage) => Promise<void>;
  reset: () => void;
}

const message = (error: unknown) => (error instanceof Error ? error.message : String(error));

export const useInvestigatorStore = create<InvestigatorState>((set, get) => ({
  projectId: null,
  activeRun: null,
  isLoading: false,
  error: null,

  startRun: async (projectId, prompt, scope, autoApprove = false) => {
    set({ isLoading: true, error: null });
    try {
      const run = await api.agent.start(projectId, { prompt, scope, auto_approve: autoApprove });
      set({ projectId, activeRun: run, isLoading: false });
    } catch (error) {
      set({ error: message(error), isLoading: false });
      throw error;
    }
  },

  loadActiveRun: async (projectId) => {
    set({ projectId, isLoading: true, error: null });
    try {
      const runs = await api.agent.listRuns(projectId, undefined, 1);
      set({ projectId, activeRun: runs[0] ?? null, isLoading: false });
    } catch (error) {
      set({ error: message(error), isLoading: false });
    }
  },

  refreshRun: async (projectId, runId) => {
    try {
      const run = await api.agent.getRun(projectId, runId);
      // Ignore a late response for a project / run the panel no longer shows.
      if (get().projectId !== projectId || (get().activeRun && get().activeRun?.id !== runId)) return;
      set({ activeRun: run, error: null });
    } catch (error) {
      set({ error: message(error) });
    }
  },

  cancelRun: async (projectId, runId) => {
    const targetRunId = runId ?? get().activeRun?.id;
    if (!targetRunId) return;
    set({ isLoading: true, error: null });
    try {
      const run = await api.agent.cancel(projectId, targetRunId);
      set({ activeRun: run, isLoading: false });
    } catch (error) {
      set({ error: message(error), isLoading: false });
    }
  },

  retryRun: async (projectId, runId) => {
    const targetRunId = runId ?? get().activeRun?.id;
    if (!targetRunId) return;
    set({ isLoading: true, error: null });
    try {
      const run = await api.agent.retry(projectId, targetRunId);
      set({ activeRun: run, isLoading: false });
    } catch (error) {
      set({ error: message(error), isLoading: false });
    }
  },

  approveStep: async (projectId, runId, stepId, approveAll = false) => {
    set({ isLoading: true, error: null });
    try {
      await api.agent.approveStep(projectId, runId, stepId, undefined, approveAll);
      await get().refreshRun(projectId, runId);
      set({ isLoading: false });
    } catch (error) {
      set({ error: message(error), isLoading: false });
    }
  },

  rejectStep: async (projectId, runId, stepId) => {
    set({ isLoading: true, error: null });
    try {
      await api.agent.rejectStep(projectId, runId, stepId);
      await get().refreshRun(projectId, runId);
      set({ isLoading: false });
    } catch (error) {
      set({ error: message(error), isLoading: false });
    }
  },

  clearRun: () => {
    if (isRunActive(get().activeRun)) return;
    set({ activeRun: null, error: null });
  },

  handleMessage: async (projectId, msg) => {
    const { projectId: current, activeRun } = get();
    if (current !== projectId) return;
    if (activeRun && activeRun.id !== msg.run_id && isRunActive(activeRun)) return;
    set({ activeRun: activeRun && activeRun.id === msg.run_id ? activeRun : null });
    await get().refreshRun(projectId, msg.run_id);
  },

  reset: () => {
    set({ projectId: null, activeRun: null, isLoading: false, error: null });
  },
}));
