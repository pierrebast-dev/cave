import Graph from "graphology";

/**
 * Display graph for collapsed clusters (docs/STEP4-SPEC.md §3): the store graph is
 * never modified. When at least one cluster is collapsed, the canvas renders a copy in
 * which each collapsed cluster gets one extra node, its members are flagged
 * `collapsedInto` (hidden by the node reducer) and edges touching members are re-routed
 * to the cluster node (aggregated per pair, internal edges dropped).
 */

export const CLUSTER_NODE_PREFIX = "cluster:";
export const CLUSTER_EDGE_PREFIX = "cluster-edge:";

export function clusterNodeKey(clusterId: string): string {
  return `${CLUSTER_NODE_PREFIX}${clusterId}`;
}

export function isClusterNodeKey(key: string): boolean {
  return key.startsWith(CLUSTER_NODE_PREFIX);
}

export function clusterIdFromNodeKey(key: string): string | null {
  return isClusterNodeKey(key) ? key.slice(CLUSTER_NODE_PREFIX.length) : null;
}

export function isSyntheticEdgeKey(key: string): boolean {
  return key.startsWith(CLUSTER_EDGE_PREFIX);
}

export interface CollapsedClusterInput {
  id: string;
  name: string;
  color: string;
  memberIds: string[];
}

export function clusterNodeLabel(name: string, count: number): string {
  return `${name} · ${count}`;
}

export function buildCollapsedGraph(source: Graph, collapsed: CollapsedClusterInput[]): Graph {
  const display = source.copy() as Graph;
  const memberToNode = new Map<string, string>();

  for (const cluster of collapsed) {
    const members = cluster.memberIds.filter((id) => source.hasNode(id) && !memberToNode.has(id));
    if (members.length === 0) continue;
    const key = clusterNodeKey(cluster.id);
    let sx = 0;
    let sy = 0;
    for (const id of members) {
      sx += Number(source.getNodeAttribute(id, "x")) || 0;
      sy += Number(source.getNodeAttribute(id, "y")) || 0;
      memberToNode.set(id, key);
      display.setNodeAttribute(id, "collapsedInto", cluster.id);
    }
    display.addNode(key, {
      x: sx / members.length,
      y: sy / members.length,
      size: 12 + Math.min(10, Math.sqrt(members.length) * 2.5),
      label: clusterNodeLabel(cluster.name, members.length),
      type: "circle",
      isCluster: true,
      clusterId: cluster.id,
      clusterColor: cluster.color,
      memberCount: members.length,
    });
  }

  if (memberToNode.size === 0) return display;

  source.forEachEdge((edgeId, attrs, src, tgt) => {
    const from = memberToNode.get(src) ?? src;
    const to = memberToNode.get(tgt) ?? tgt;
    if (from === src && to === tgt) return; // untouched edge
    if (from === to) return; // internal to one collapsed cluster
    const key = `${CLUSTER_EDGE_PREFIX}${from}->${to}`;
    if (display.hasEdge(key)) {
      const count = (display.getEdgeAttribute(key, "count") as number) + 1;
      display.mergeEdgeAttributes(key, { count, label: `${count} links` });
      (display.getEdgeAttribute(key, "memberEdgeIds") as string[]).push(edgeId);
    } else {
      display.addEdgeWithKey(key, from, to, {
        label: attrs.label ?? "",
        size: attrs.size,
        color: attrs.color,
        count: 1,
        synthetic: true,
        memberEdgeIds: [edgeId],
      });
    }
  });

  return display;
}

export interface Point {
  x: number;
  y: number;
}

/** Convex hull (Andrew's monotone chain), counter-clockwise; 0–2 points are returned as-is. */
export function convexHull(points: Point[]): Point[] {
  const unique = [...new Map(points.map((p) => [`${p.x},${p.y}`, p])).values()];
  if (unique.length < 3) return unique;
  const sorted = unique.sort((a, b) => a.x - b.x || a.y - b.y);
  const cross = (o: Point, a: Point, b: Point) => (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x);
  const lower: Point[] = [];
  for (const p of sorted) {
    while (lower.length >= 2 && cross(lower[lower.length - 2], lower[lower.length - 1], p) <= 0) lower.pop();
    lower.push(p);
  }
  const upper: Point[] = [];
  for (let i = sorted.length - 1; i >= 0; i--) {
    const p = sorted[i];
    while (upper.length >= 2 && cross(upper[upper.length - 2], upper[upper.length - 1], p) <= 0) upper.pop();
    upper.push(p);
  }
  return [...lower.slice(0, -1), ...upper.slice(0, -1)];
}

/** Mean position of the members still in the graph (used to place a collapsed cluster). */
export function membersCentroid(graph: Graph, memberIds: string[]): Point | null {
  let sx = 0;
  let sy = 0;
  let n = 0;
  for (const id of memberIds) {
    if (!graph.hasNode(id)) continue;
    sx += Number(graph.getNodeAttribute(id, "x")) || 0;
    sy += Number(graph.getNodeAttribute(id, "y")) || 0;
    n++;
  }
  return n ? { x: sx / n, y: sy / n } : null;
}
