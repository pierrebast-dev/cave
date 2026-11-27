import Graph from "graphology";
import { describe, expect, it } from "vitest";

import {
  buildCollapsedGraph,
  clusterIdFromNodeKey,
  clusterNodeKey,
  convexHull,
  isClusterNodeKey,
  isSyntheticEdgeKey,
  membersCentroid,
} from "./clusterGraph";

/** a, b in the cluster; c, d outside. a→b internal, a→c and b→c external, c→d untouched. */
function sampleGraph() {
  const g = new Graph({ multi: true, type: "directed" });
  g.addNode("a", { x: 0, y: 0, size: 10, label: "A" });
  g.addNode("b", { x: 10, y: 0, size: 10, label: "B" });
  g.addNode("c", { x: 50, y: 50, size: 10, label: "C" });
  g.addNode("d", { x: 80, y: 50, size: 10, label: "D" });
  g.addEdgeWithKey("ab", "a", "b", { label: "knows", size: 1 });
  g.addEdgeWithKey("ac", "a", "c", { label: "works_at", size: 1 });
  g.addEdgeWithKey("bc", "b", "c", { label: "works_at", size: 1 });
  g.addEdgeWithKey("cd", "c", "d", { label: "owns", size: 1 });
  return g;
}

const famille = { id: "k1", name: "Famille", color: "#7FA7D9", memberIds: ["a", "b"] };

describe("cluster node keys", () => {
  it("round-trips cluster ids", () => {
    const key = clusterNodeKey("k1");

    expect(isClusterNodeKey(key)).toBe(true);
    expect(clusterIdFromNodeKey(key)).toBe("k1");
    expect(clusterIdFromNodeKey("entity-id")).toBeNull();
  });
});

describe("buildCollapsedGraph", () => {
  it("never modifies the store graph", () => {
    const source = sampleGraph();
    const display = buildCollapsedGraph(source, [famille]);

    expect(display).not.toBe(source);
    expect(source.order).toBe(4);
    expect(source.size).toBe(4);
    expect(source.getNodeAttribute("a", "collapsedInto")).toBeUndefined();
  });

  it("adds one node per collapsed cluster at the members' centroid, with name and count", () => {
    const display = buildCollapsedGraph(sampleGraph(), [famille]);
    const key = clusterNodeKey("k1");

    expect(display.hasNode(key)).toBe(true);
    expect(display.getNodeAttributes(key)).toMatchObject({
      x: 5,
      y: 0,
      isCluster: true,
      clusterId: "k1",
      clusterColor: "#7FA7D9",
      memberCount: 2,
      label: "Famille · 2",
    });
    expect(display.getNodeAttribute("a", "collapsedInto")).toBe("k1");
    expect(display.getNodeAttribute("c", "collapsedInto")).toBeUndefined();
  });

  it("re-routes member edges to the cluster node, aggregated per pair, dropping internal ones", () => {
    const display = buildCollapsedGraph(sampleGraph(), [famille]);
    const key = clusterNodeKey("k1");
    const rerouted = display.edges(key, "c");

    expect(rerouted).toHaveLength(1);
    expect(isSyntheticEdgeKey(rerouted[0])).toBe(true);
    expect(display.getEdgeAttributes(rerouted[0])).toMatchObject({
      count: 2,
      label: "2 links",
      memberEdgeIds: ["ac", "bc"],
    });
    // Internal edge a→b has no synthetic copy; the untouched c→d stays as-is.
    expect(display.edges(key, key)).toHaveLength(0);
    expect(display.hasEdge("cd")).toBe(true);
  });

  it("ignores members missing from the graph and empty clusters", () => {
    const display = buildCollapsedGraph(sampleGraph(), [
      { ...famille, memberIds: ["a", "ghost"] },
      { id: "k2", name: "Empty", color: "#D98E8E", memberIds: ["ghost"] },
    ]);

    expect(display.getNodeAttribute(clusterNodeKey("k1"), "memberCount")).toBe(1);
    expect(display.hasNode(clusterNodeKey("k2"))).toBe(false);
  });

  it("returns an unchanged copy when nothing is collapsed", () => {
    const display = buildCollapsedGraph(sampleGraph(), []);

    expect(display.order).toBe(4);
    expect(display.size).toBe(4);
  });
});

describe("geometry helpers", () => {
  it("computes a convex hull and drops interior points", () => {
    const hull = convexHull([
      { x: 0, y: 0 },
      { x: 10, y: 0 },
      { x: 10, y: 10 },
      { x: 0, y: 10 },
      { x: 5, y: 5 },
    ]);

    expect(hull).toHaveLength(4);
    expect(hull).not.toContainEqual({ x: 5, y: 5 });
    expect(
      convexHull([
        { x: 1, y: 1 },
        { x: 1, y: 1 },
      ]),
    ).toHaveLength(1);
  });

  it("averages member positions", () => {
    expect(membersCentroid(sampleGraph(), ["a", "b", "ghost"])).toEqual({ x: 5, y: 0 });
    expect(membersCentroid(sampleGraph(), ["ghost"])).toBeNull();
  });
});
