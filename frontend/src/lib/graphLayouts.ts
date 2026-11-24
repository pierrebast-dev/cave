import Graph from "graphology";
import forceAtlas2 from "graphology-layout-forceatlas2";
import { circular } from "graphology-layout";
import type { Entity } from "../types/entity";

export type GraphLayoutPreset = "force" | "fcose" | "sugiyama" | "circular" | "grid";

export const DEFAULT_GRAPH_LAYOUT: GraphLayoutPreset = "force";

export interface GraphLayoutOption {
  id: GraphLayoutPreset;
  label: string;
  description: string;
}

export type GraphLayoutTarget = "all" | "selected" | "unpinned";

const TAU = Math.PI * 2;
const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));

export const GRAPH_LAYOUT_OPTIONS: GraphLayoutOption[] = [
  { id: "force", label: "Force-directed", description: "Balanced default for mixed investigation graphs." },
  { id: "fcose", label: "fCoSE", description: "Faster, more compact spring layout for investigation graphs." },
  { id: "sugiyama", label: "Hierarchical", description: "Layered (Sugiyama) layout for directional relationship flows." },
  { id: "circular", label: "Circular", description: "Single ring, useful for quick overview." },
  { id: "grid", label: "Grid", description: "Even spacing for dense messy graphs." },
];

interface LayoutContext {
  graph: Graph;
  entities: Map<string, Entity>;
}

interface GraphLayoutRunOptions {
  pinnedNodeIds?: Set<string>;
  selectedNodeIds?: Set<string>;
  target?: GraphLayoutTarget;
}

function applyDegreeSizing(graph: Graph, entities: Map<string, Entity>): void {
  const nodes = graph.nodes();
  if (nodes.length === 0) return;

  const degrees = nodeDegreeMap(graph);
  const maxDegree = Math.max(1, ...nodes.map((node) => degrees.get(node) ?? 0));
  const minDegree = Math.min(...nodes.map((node) => degrees.get(node) ?? 0));
  const minSize = 10;
  const maxSize = 28;

  nodes.forEach((node) => {
    const degree = degrees.get(node) ?? 0;
    const weight = Math.max(1, entities.get(node)?.weight ?? 1);
    const normalizedDegree =
      maxDegree === minDegree ? 0.35 : (degree - minDegree) / (maxDegree - minDegree);
    const weightedBase = Math.min(1, (weight - 1) / 6);
    const size = minSize + (normalizedDegree * 0.8 + weightedBase * 0.2) * (maxSize - minSize);
    graph.setNodeAttribute(node, "size", Number(size.toFixed(2)));
  });
}

function seedForcePositions(graph: Graph, entities: Map<string, Entity>): void {
  const nodes = sortedNodes(graph, entities);
  nodes.forEach((node, index) => {
    const radius = 28 * Math.sqrt(index + 1);
    const angle = index * GOLDEN_ANGLE;
    setNodePosition(graph, node, Math.cos(angle) * radius, Math.sin(angle) * radius);
  });
}

export function applyForceDirectedLayout(graph: Graph, entities: Map<string, Entity>): void {
  seedForcePositions(graph, entities);
  applyDegreeSizing(graph, entities);

  forceAtlas2.assign(graph, {
    iterations: graph.order > 200 ? 220 : 520,
    settings: {
      adjustSizes: true,
      gravity: 1,
      slowDown: graph.order > 200 ? 10 : 4,
      scalingRatio: graph.order > 200 ? 12 : 8,
      strongGravityMode: false,
      barnesHutOptimize: graph.order > 50,
      outboundAttractionDistribution: false,
      linLogMode: false,
    },
  });
}

function setNodePosition(graph: Graph, node: string, x: number, y: number): void {
  graph.setNodeAttribute(node, "x", x);
  graph.setNodeAttribute(node, "y", y);
}

function sortedNodes(graph: Graph, entities: Map<string, Entity>): string[] {
  return graph.nodes().sort((a, b) => {
    const ea = entities.get(a);
    const eb = entities.get(b);
    const typeCompare = (ea?.type ?? "").localeCompare(eb?.type ?? "");
    if (typeCompare !== 0) return typeCompare;
    return (ea?.value ?? a).localeCompare(eb?.value ?? b);
  });
}

function nodeDegreeMap(graph: Graph): Map<string, number> {
  const degrees = new Map<string, number>();
  graph.forEachNode((node) => {
    degrees.set(node, graph.degree(node));
  });
  return degrees;
}

function applyGrid({ graph, entities }: LayoutContext): void {
  const nodes = sortedNodes(graph, entities);
  if (nodes.length === 0) return;

  const columns = Math.max(2, Math.ceil(Math.sqrt(nodes.length)));
  const spacingX = 180;
  const spacingY = 140;

  nodes.forEach((node, index) => {
    const col = index % columns;
    const row = Math.floor(index / columns);
    setNodePosition(graph, node, col * spacingX, row * spacingY);
  });
}

function connectedComponents(graph: Graph): string[][] {
  const visited = new Set<string>();
  const components: string[][] = [];

  for (const start of graph.nodes()) {
    if (visited.has(start)) continue;
    const queue = [start];
    visited.add(start);
    const component: string[] = [];

    while (queue.length > 0) {
      const node = queue.shift();
      if (!node) continue;
      component.push(node);
      for (const neighbor of graph.neighbors(node)) {
        if (!visited.has(neighbor)) {
          visited.add(neighbor);
          queue.push(neighbor);
        }
      }
    }
    components.push(component);
  }

  return components.sort((a, b) => b.length - a.length);
}

function seedComponentClusters({ graph, entities }: LayoutContext): void {
  const components = connectedComponents(graph);
  const clusterGapX = 420;
  const clusterGapY = 340;
  const columns = Math.max(1, Math.ceil(Math.sqrt(components.length)));

  components.forEach((component, componentIndex) => {
    const col = componentIndex % columns;
    const row = Math.floor(componentIndex / columns);
    const centerX = col * clusterGapX;
    const centerY = row * clusterGapY;
    const ordered = component.slice().sort((a, b) => (entities.get(a)?.value ?? a).localeCompare(entities.get(b)?.value ?? b));
    const radius = Math.max(80, ordered.length * 16);

    ordered.forEach((node, index) => {
      const angle = (index / Math.max(1, ordered.length)) * TAU;
      setNodePosition(graph, node, centerX + Math.cos(angle) * radius, centerY + Math.sin(angle) * radius);
    });
  });
}

function groupNodesByKey(nodes: string[], keyFor: (node: string) => string): [string, string[]][] {
  const groups = new Map<string, string[]>();
  for (const node of nodes) {
    const key = keyFor(node);
    const list = groups.get(key) ?? [];
    list.push(node);
    groups.set(key, list);
  }
  return [...groups.entries()].sort((a, b) => a[0].localeCompare(b[0]));
}

function shortestPathMap(graph: Graph, start: string): Map<string, number> {
  const distances = new Map<string, number>([[start, 0]]);
  const queue = [start];
  while (queue.length > 0) {
    const node = queue.shift();
    if (!node) continue;
    const currentDistance = distances.get(node) ?? 0;
    for (const neighbor of graph.neighbors(node)) {
      if (distances.has(neighbor)) continue;
      distances.set(neighbor, currentDistance + 1);
      queue.push(neighbor);
    }
  }
  return distances;
}

function applyFcose(graph: Graph, entities: Map<string, Entity>): void {
  seedForcePositions(graph, entities);
  seedComponentClusters({ graph, entities });
  applyDegreeSizing(graph, entities);

  forceAtlas2.assign(graph, {
    iterations: 260,
    settings: {
      adjustSizes: true,
      gravity: 1.4,
      strongGravityMode: true,
      slowDown: 5,
      scalingRatio: 7,
      barnesHutOptimize: graph.order > 50,
      outboundAttractionDistribution: false,
      linLogMode: true,
    },
  });
}

function topologicalLayers(graph: Graph, orderedNodes: string[]): Map<string, number> {
  const layerByNode = new Map<string, number>();
  const indegree = new Map<string, number>();
  const queue: string[] = [];

  for (const node of orderedNodes) {
    const degree = typeof graph.inDegree === "function" ? graph.inDegree(node) : graph.degree(node);
    indegree.set(node, degree);
    if (degree === 0) {
      queue.push(node);
      layerByNode.set(node, 0);
    }
  }

  const remaining = new Set(orderedNodes);
  while (queue.length > 0) {
    const node = queue.shift()!;
    remaining.delete(node);
    const currentLayer = layerByNode.get(node) ?? 0;
    const neighbors = typeof graph.outNeighbors === "function" ? graph.outNeighbors(node) : graph.neighbors(node);
    for (const neighbor of neighbors) {
      const nextLayer = Math.max(layerByNode.get(neighbor) ?? 0, currentLayer + 1);
      layerByNode.set(neighbor, nextLayer);
      const nextIndegree = (indegree.get(neighbor) ?? 0) - 1;
      indegree.set(neighbor, nextIndegree);
      if (nextIndegree <= 0) {
        queue.push(neighbor);
      }
    }
  }

  if (remaining.size > 0) {
    const components = connectedComponents(graph);
    for (const component of components) {
      const anchor = component[0];
      if (!anchor || !remaining.has(anchor)) continue;
      const distances = shortestPathMap(graph, anchor);
      for (const node of component) {
        if (!layerByNode.has(node)) layerByNode.set(node, distances.get(node) ?? 0);
      }
    }
  }

  return layerByNode;
}

function applySugiyama({ graph, entities }: LayoutContext): void {
  const nodes = sortedNodes(graph, entities);
  const layerByNode = topologicalLayers(graph, nodes);
  const groups = groupNodesByKey(nodes, (node) => String(layerByNode.get(node) ?? 0))
    .sort((a, b) => Number(a[0]) - Number(b[0]));

  const layerGapY = 180;
  const nodeGapX = 180;
  groups.forEach(([layer, layerNodes]) => {
    const numericLayer = Number(layer) || 0;
    const sortedLayerNodes = layerNodes.slice().sort((a, b) => {
      const degreeDiff = graph.degree(b) - graph.degree(a);
      if (degreeDiff !== 0) return degreeDiff;
      return (entities.get(a)?.value ?? a).localeCompare(entities.get(b)?.value ?? b);
    });
    const totalWidth = Math.max(0, (sortedLayerNodes.length - 1) * nodeGapX);
    sortedLayerNodes.forEach((node, index) => {
      const x = index * nodeGapX - totalWidth / 2;
      const y = numericLayer * layerGapY;
      setNodePosition(graph, node, x, y);
    });
  });
}

export function applyGraphLayout(
  preset: GraphLayoutPreset,
  graph: Graph,
  entities: Map<string, Entity>,
  options: GraphLayoutRunOptions = {},
): void {
  if (graph.order < 2) return;

  const pinnedNodeIds = options.pinnedNodeIds ?? new Set<string>();
  const selectedNodeIds = options.selectedNodeIds ?? new Set<string>();
  const target = options.target ?? "unpinned";
  const nodes = new Set(graph.nodes());
  const effectivePinnedNodeIds = new Set<string>();

  if (target === "selected") {
    for (const node of nodes) {
      if (!selectedNodeIds.has(node)) effectivePinnedNodeIds.add(node);
    }
    for (const node of pinnedNodeIds) {
      if (!selectedNodeIds.has(node)) effectivePinnedNodeIds.add(node);
    }
  } else if (target === "unpinned") {
    for (const node of pinnedNodeIds) effectivePinnedNodeIds.add(node);
  }

  const pinnedPositions = new Map<string, { x: number; y: number; size: number | null }>();
  for (const node of effectivePinnedNodeIds) {
    if (!graph.hasNode(node)) continue;
    const attrs = graph.getNodeAttributes(node) as { x?: number; y?: number; size?: number };
    pinnedPositions.set(node, {
      x: Number(attrs.x) || 0,
      y: Number(attrs.y) || 0,
      size: typeof attrs.size === "number" ? attrs.size : null,
    });
  }

  const ctx = { graph, entities };
  switch (preset) {
    case "fcose":
      applyFcose(graph, entities);
      break;
    case "sugiyama":
      applySugiyama(ctx);
      break;
    case "circular":
      circular.assign(graph);
      break;
    case "grid":
      applyGrid(ctx);
      break;
    case "force":
    default:
      applyForceDirectedLayout(graph, entities);
      break;
  }

  for (const [node, position] of pinnedPositions) {
    if (!graph.hasNode(node)) continue;
    graph.setNodeAttribute(node, "x", position.x);
    graph.setNodeAttribute(node, "y", position.y);
    if (position.size !== null) {
      graph.setNodeAttribute(node, "size", position.size);
    }
  }
}
