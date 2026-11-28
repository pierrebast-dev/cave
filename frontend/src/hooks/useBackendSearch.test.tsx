import { act, useEffect } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "../api/client";
import { SEARCH_DEBOUNCE_MS, useBackendSearch } from "./useBackendSearch";
import type { SearchResponse } from "../types/resolution";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

vi.mock("../api/client", () => ({ api: { search: { project: vi.fn() } } }));

const response: SearchResponse = {
  query: "dupont",
  engine: "fts5",
  hits: [
    {
      kind: "entity",
      id: "e1",
      project_id: "p1",
      project_name: null,
      title: "Jean Dupont",
      snippet: "Jean Dupont",
      highlights: [[5, 11]],
      entity_id: "e1",
      entity_type: "Person",
      relationship_id: null,
      score: 3,
    },
  ],
};

const seen: { current: ReturnType<typeof useBackendSearch> | null } = { current: null };
function Probe({ projectId, query }: { projectId: string | null; query: string }) {
  const result = useBackendSearch(projectId, query);
  useEffect(() => {
    seen.current = result;
  });
  return null;
}

describe("useBackendSearch", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.clearAllMocks();
    seen.current = null;
    container = document.createElement("div");
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    vi.useRealTimers();
  });

  it("debounces: only the last query is sent", async () => {
    vi.mocked(api.search.project).mockResolvedValue(response);
    for (const q of ["d", "du", "dupont"]) {
      act(() => root.render(<Probe projectId="p1" query={q} />));
      act(() => vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS / 3));
    }
    expect(api.search.project).not.toHaveBeenCalled();
    await act(async () => {
      vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS);
    });
    expect(api.search.project).toHaveBeenCalledTimes(1);
    expect(vi.mocked(api.search.project).mock.calls[0][1]).toBe("dupont");
    expect(seen.current?.hits.map((h) => h.title)).toEqual(["Jean Dupont"]);
    expect(seen.current?.loading).toBe(false);
  });

  it("does nothing without a project or a query", () => {
    act(() => root.render(<Probe projectId={null} query="dupont" />));
    act(() => root.render(<Probe projectId="p1" query="   " />));
    act(() => vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS * 2));
    expect(api.search.project).not.toHaveBeenCalled();
    expect(seen.current).toEqual({ hits: [], loading: false, failed: false });
  });

  it("reports failure so the caller can fall back", async () => {
    vi.spyOn(console, "warn").mockImplementation(() => {});
    vi.mocked(api.search.project).mockRejectedValue(new Error("boom"));
    act(() => root.render(<Probe projectId="p1" query="dupont" />));
    await act(async () => {
      vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS);
    });
    expect(seen.current?.failed).toBe(true);
  });
});
