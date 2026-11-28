import { beforeEach, describe, expect, it, vi } from "vitest";

const camera = { animate: vi.fn(), setState: vi.fn(), getState: () => ({ ratio: 1.5 }) };
const sigma = { getNodeDisplayData: vi.fn(), getCamera: () => camera };
vi.mock("@/stores/sigmaRef", () => ({ getSigmaRef: () => sigma }));

const graphState = {
  entities: new Map<string, unknown>(),
  loadGraph: vi.fn(),
  setCenterView: vi.fn(),
  selectNodes: vi.fn(),
};
vi.mock("@/stores/graphStore", () => ({ useGraphStore: { getState: () => graphState } }));

import { focusDiscoveredEntity } from "./focusEntity";

describe("focusDiscoveredEntity", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    graphState.entities = new Map();
    sigma.getNodeDisplayData.mockReturnValue({ x: 0.2, y: 0.7 });
  });

  it("switches to the graph, selects the entity and centres the camera on it", async () => {
    graphState.entities.set("e1", {});
    await expect(focusDiscoveredEntity("p1", "e1")).resolves.toBe(true);
    expect(graphState.loadGraph).not.toHaveBeenCalled();
    expect(graphState.setCenterView).toHaveBeenCalledWith("graph");
    expect(graphState.selectNodes).toHaveBeenCalledWith(["e1"]);
    expect(camera.animate).toHaveBeenCalledWith({ x: 0.2, y: 0.7, ratio: 0.8 }, { duration: 300 });
  });

  it("reloads the graph when the entity was created after it was loaded", async () => {
    graphState.loadGraph.mockImplementation(async () => {
      graphState.entities.set("new", {});
    });
    await expect(focusDiscoveredEntity("p1", "new")).resolves.toBe(true);
    expect(graphState.loadGraph).toHaveBeenCalledWith("p1");
    expect(graphState.selectNodes).toHaveBeenCalledWith(["new"]);
  });

  it("returns false for an entity that no longer exists", async () => {
    await expect(focusDiscoveredEntity("p1", "gone")).resolves.toBe(false);
    expect(graphState.selectNodes).not.toHaveBeenCalled();
  });
});
