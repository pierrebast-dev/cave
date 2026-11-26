import { beforeEach, describe, expect, it } from "vitest";
import { useUIStore } from "./uiStore";
import { viewForKey, VIEWS } from "../lib/views";

describe("viewForKey", () => {
  it("maps 1–4 to graph, map, timeline, tree", () => {
    expect(["1", "2", "3", "4"].map(viewForKey)).toEqual(["graph", "map", "timeline", "tree"]);
    expect(VIEWS).toHaveLength(4);
  });

  it("ignores other keys", () => {
    expect(viewForKey("5")).toBeNull();
    expect(viewForKey("g")).toBeNull();
  });
});

describe("uiStore", () => {
  beforeEach(() => {
    useUIStore.setState({ leftOpen: true, rightOpen: true, rightMode: "inspector", pendingDeleteIds: null });
  });

  it("toggleRight switches mode when another mode is open", () => {
    useUIStore.getState().toggleRight("agent");
    expect(useUIStore.getState()).toMatchObject({ rightOpen: true, rightMode: "agent" });
  });

  it("toggleRight closes the panel when the same mode is open", () => {
    useUIStore.getState().toggleRight("inspector");
    expect(useUIStore.getState().rightOpen).toBe(false);
    useUIStore.getState().toggleRight("inspector");
    expect(useUIStore.getState()).toMatchObject({ rightOpen: true, rightMode: "inspector" });
  });

  it("requestDelete ignores an empty selection", () => {
    useUIStore.getState().requestDelete([]);
    expect(useUIStore.getState().pendingDeleteIds).toBeNull();
    useUIStore.getState().requestDelete(["a", "b"]);
    expect(useUIStore.getState().pendingDeleteIds).toEqual(["a", "b"]);
    useUIStore.getState().cancelDelete();
    expect(useUIStore.getState().pendingDeleteIds).toBeNull();
  });
});
