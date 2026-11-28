import { useEffect, useState } from "react";

import { api } from "@/api/client";
import type { SearchHit } from "@/types/resolution";

export const SEARCH_DEBOUNCE_MS = 150;

interface BackendSearchState {
  hits: SearchHit[];
  loading: boolean;
  /** Set when the request failed: the caller falls back to in-memory matching. */
  failed: boolean;
}

/**
 * Debounced full-text search in one investigation (SQLite FTS5 on the backend,
 * docs/STEP6-SPEC.md §2). Older requests are aborted, so a slow answer never
 * overwrites a newer one.
 */
export function useBackendSearch(projectId: string | null | undefined, query: string, limit = 20): BackendSearchState {
  const [state, setState] = useState<BackendSearchState & { key: string }>({
    key: "",
    hits: [],
    loading: false,
    failed: false,
  });
  const q = query.trim();
  const key = projectId && q ? `${projectId}\u0000${q}` : "";

  useEffect(() => {
    if (!key || !projectId) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      setState((s) => ({ ...s, key, loading: true }));
      api.search
        .project(projectId, q, { limit, signal: controller.signal })
        .then((res) => setState({ key, hits: res.hits, loading: false, failed: false }))
        .catch((err: unknown) => {
          if (controller.signal.aborted) return;
          console.warn("search failed", err);
          setState({ key, hits: [], loading: false, failed: true });
        });
    }, SEARCH_DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [key, projectId, q, limit]);

  // While a newer query is pending, keep the previous hits on screen (no flicker).
  if (!key) return { hits: [], loading: false, failed: false };
  if (state.key !== key) return { hits: state.hits, loading: true, failed: false };
  return { hits: state.hits, loading: state.loading, failed: state.failed };
}
