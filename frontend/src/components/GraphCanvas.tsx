import { useEffect, useRef, useCallback, useMemo, useState } from "react";
import type Graph from "graphology";
import Sigma from "sigma";
import type { NodeDisplayData } from "sigma/types";
import { useGraphStore } from "../stores/graphStore";
import { useProjectStore } from "../stores/projectStore";
import { useClusterStore } from "../stores/clusterStore";
import { useResolutionStore } from "../stores/resolutionStore";
import { pairKey } from "../lib/resolution";
import { setSigmaRef } from "../stores/sigmaRef";
import { setGraphExportHandler } from "../stores/graphExport";
import { applyGraphLayout } from "../lib/graphLayouts";
import { ENTITY_TYPE_META } from "../types/entity";
import { ProtectedMediaImage } from "./ProtectedMediaImage";
import {
  BASE_EDGE_COLOR,
  CLUSTER_BORDER_WIDTH,
  EDGE_LABEL_COLOR,
  NODE_BORDER,
  NODE_FILL,
  NODE_SELECTED_BORDER,
  NODE_SELECTED_BORDER_WIDTH,
  edgeStyle,
  getGraphPalette,
  hexToRgba,
  isEdgeLabelVisible,
  nodeRingStyle,
  withAlpha,
  APP_THEME,
  type LabelStyle,
} from "../lib/graphTheme";
import { NodeDiscProgram } from "../lib/graphNodeProgram";
import { getNodeIcon } from "../lib/graphIcons";
import { fitGraphToView } from "../lib/graphCamera";
import {
  buildCollapsedGraph,
  clusterIdFromNodeKey,
  convexHull,
  isClusterNodeKey,
  isSyntheticEdgeKey,
  type CollapsedClusterInput,
  type Point,
} from "../lib/clusterGraph";
import { liveMembers } from "../lib/clusters";

/** Person photos stay DOM overlays (they need the authenticated media fetch). */
interface NodeImageOverlay {
  id: string;
  x: number;
  y: number;
  size: number;
  imageUrl: string;
  projectId: string | null;
}

/** Halo alpha behind cluster members (docs/STEP4-SPEC.md §3: alpha ≈ 0.10). */
const HALO_ALPHA = 0.1;
const HALO_LABEL_ALPHA = 0.85;
const FADED_ALPHA = 0x44;

function getPersonNodeImage(
  entity: { type: string; properties?: Record<string, unknown> | null },
): string | null {
  if (entity.type !== "Person") return null;
  const imageUrl = entity.properties?.visual_image_url;
  if (typeof imageUrl !== "string") return null;
  const trimmed = imageUrl.trim();
  return trimmed || null;
}

interface HoverNodeData {
  x: number;
  y: number;
  size: number;
  label?: string | null;
  color?: string;
  highlightedLabelColor?: string;
  highlightedLabelBackground?: string;
}

interface HoverLabelSettings {
  labelSize: number;
  labelFont: string;
  labelWeight?: string | number;
}

/** Hover drawer for the current theme; nodes without their own label style use `fallback`. */
function createNodeHoverDrawer(fallback: LabelStyle) {
  return (context: CanvasRenderingContext2D, data: HoverNodeData, settings: HoverLabelSettings) =>
    drawHighlightedNodeHover(context, data, settings, fallback);
}

function drawHighlightedNodeHover(
  context: CanvasRenderingContext2D,
  data: HoverNodeData,
  settings: HoverLabelSettings,
  fallback: LabelStyle,
) {
  if (!data.label) return;

  const fontSize = settings.labelSize ?? 12;
  const fontFamily = settings.labelFont ?? "sans-serif";
  const fontWeight = settings.labelWeight ?? 600;
  const label = data.label;
  const paddingX = 6;
  const paddingY = 3;
  const offsetX = data.size + 8;
  const textX = data.x + offsetX;
  const textY = data.y + fontSize / 3;

  context.save();
  context.font = `${fontWeight} ${fontSize}px ${fontFamily}`;
  const textWidth = context.measureText(label).width;
  const boxX = textX - paddingX;
  const boxY = data.y - fontSize / 2 - paddingY;

  context.beginPath();
  context.roundRect(boxX, boxY, textWidth + paddingX * 2, fontSize + paddingY * 2, 5);
  context.closePath();
  context.fillStyle = data.highlightedLabelBackground ?? fallback.background;
  context.shadowColor = "rgba(0, 0, 0, 0.45)";
  context.shadowBlur = 10;
  context.shadowOffsetY = 2;
  context.fill();

  context.shadowBlur = 0;
  context.shadowOffsetY = 0;
  context.fillStyle = data.highlightedLabelColor ?? fallback.color;
  context.fillText(label, textX, textY);
  context.restore();
}

type LabelBox = { x1: number; y1: number; x2: number; y2: number; key?: string };

/** Above this many nodes, label/disc collision checks are skipped (quadratic). */
const LABEL_COLLISION_MAX_NODES = 1500;

const overlaps = (a: LabelBox, b: LabelBox) => a.x1 < b.x2 && a.x2 > b.x1 && a.y1 < b.y2 && a.y2 > b.y1;

/**
 * Node label drawer that skips a label overlapping a label already drawn in this frame
 * or another node's disc (Sigma's label grid only thins labels per cell). Bigger nodes
 * are drawn first, so they win; a skipped label still shows on hover / selection.
 */
function createCollisionAwareLabelDrawer(state: { labels: LabelBox[]; discs: LabelBox[] }) {
  return (
    context: CanvasRenderingContext2D,
    data: { key?: string; x: number; y: number; size: number; label?: string | null; forceLabel?: boolean },
    settings: { labelSize: number; labelFont: string; labelWeight: string; labelColor: { color?: string } },
  ) => {
    if (!data.label) return;
    const size = settings.labelSize;
    context.font = `${settings.labelWeight} ${size}px ${settings.labelFont}`;
    const width = context.measureText(data.label).width;
    const box = {
      x1: data.x + data.size + 3,
      y1: data.y - size / 2 - 2,
      x2: data.x + data.size + 3 + width,
      y2: data.y + size / 2 + 2,
    };
    const hit =
      state.labels.some((b) => overlaps(box, b)) ||
      state.discs.some((d) => d.key !== data.key && overlaps(box, d));
    if (hit && !data.forceLabel) return;
    state.labels.push(box);
    context.fillStyle = settings.labelColor.color ?? "#E5E5EA";
    context.fillText(data.label, box.x1, data.y + size / 3);
  };
}

/** Size a plain overlay canvas to the renderer, honouring the device pixel ratio. */
function prepareOverlayCanvas(canvas: HTMLCanvasElement, width: number, height: number): CanvasRenderingContext2D | null {
  const ratio = window.devicePixelRatio || 1;
  const pixelWidth = Math.round(width * ratio);
  const pixelHeight = Math.round(height * ratio);
  if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
    canvas.width = pixelWidth;
    canvas.height = pixelHeight;
  }
  canvas.style.width = `${width}px`;
  canvas.style.height = `${height}px`;
  canvas.style.pointerEvents = "none";
  const context = canvas.getContext("2d");
  if (!context) return null;
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  context.clearRect(0, 0, width, height);
  return context;
}

type RenderedNode = { x: number; y: number; size: number };

/** Viewport position + pixel radius of a rendered node, or null when not displayed. */
function viewportNode(renderer: Sigma, node: string): RenderedNode | null {
  const data = renderer.getNodeDisplayData(node);
  if (!data || data.hidden) return null;
  const point = renderer.framedGraphToViewport(data);
  return { x: point.x, y: point.y, size: renderer.scaleSize(data.size) };
}

let haloScratch: HTMLCanvasElement | null = null;

/** One translucent halo (rounded hull around member discs) + the cluster name above it. */
function drawClusterHalo(
  context: CanvasRenderingContext2D,
  nodes: RenderedNode[],
  color: string,
  name: string,
  width: number,
  height: number,
  font: string,
) {
  if (nodes.length === 0) return;
  const pad = Math.max(...nodes.map((n) => n.size)) + 18;
  const hull = convexHull(nodes.map((n): Point => ({ x: n.x, y: n.y })));

  // Opaque shape on a scratch canvas, composited once at the halo alpha: no double
  // alpha where the fill and the rounded stroke overlap.
  const ratio = window.devicePixelRatio || 1;
  haloScratch ??= document.createElement("canvas");
  const scratch = haloScratch;
  if (scratch.width !== Math.round(width * ratio) || scratch.height !== Math.round(height * ratio)) {
    scratch.width = Math.round(width * ratio);
    scratch.height = Math.round(height * ratio);
  }
  const s = scratch.getContext("2d");
  if (!s) return;
  s.setTransform(ratio, 0, 0, ratio, 0, 0);
  s.clearRect(0, 0, width, height);
  s.fillStyle = color;
  s.strokeStyle = color;
  s.lineWidth = pad * 2;
  s.lineJoin = "round";
  s.lineCap = "round";
  s.beginPath();
  if (hull.length === 1) {
    s.arc(hull[0].x, hull[0].y, pad, 0, Math.PI * 2);
    s.fill();
  } else {
    s.moveTo(hull[0].x, hull[0].y);
    for (const p of hull.slice(1)) s.lineTo(p.x, p.y);
    s.closePath();
    s.fill();
    s.stroke();
  }

  context.save();
  context.setTransform(1, 0, 0, 1, 0, 0);
  context.globalAlpha = HALO_ALPHA;
  context.drawImage(scratch, 0, 0);
  context.restore();

  // Name just inside the top of the halo, kept on screen.
  const topNode = nodes.reduce((best, n) => (n.y < best.y ? n : best), nodes[0]);
  const top = Math.max(4, topNode.y - pad + 3);
  context.save();
  context.font = font;
  const half = context.measureText(name).width / 2;
  const cx = Math.min(Math.max(topNode.x, half + 4), width - half - 4);
  context.textAlign = "center";
  context.textBaseline = "top";
  context.fillStyle = hexToRgba(color, HALO_LABEL_ALPHA);
  context.fillText(name, cx, top);
  context.restore();
}

export function GraphCanvas() {
  const wrapperRef = useRef<HTMLDivElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const sigmaRef = useRef<Sigma | null>(null);
  const {
    graph,
    entities,
    edges,
    pinnedNodeIds,
    selectNode,
    selectNodes,
    clearSelection,
    selectEdge,
    selectedNodeIds,
    selectedEdgeId,
    hiddenNodeIds,
    hiddenEdgeIds,
    declutterState,
    nodeOverlay,
    recordNodeMove,
    connectionDraft,
  } = useGraphStore();
  const { currentProject } = useProjectStore();
  const clusters = useClusterStore((s) => s.clusters);
  const strongPairs = useResolutionStore((s) => s.strongPairs);
  const setClusterCollapsed = useClusterStore((s) => s.setCollapsed);
  const resolvedTheme = APP_THEME;
  const [hoveredEdgeId, setHoveredEdgeId] = useState<string | null>(null);
  const [hoveredNodeId, setHoveredNodeId] = useState<string | null>(null);
  const [imageOverlays, setImageOverlays] = useState<NodeImageOverlay[]>([]);
  const [selectionBox, setSelectionBox] = useState<null | {
    startX: number;
    startY: number;
    x: number;
    y: number;
  }>(null);
  const selectionStateRef = useRef<null | {
    startX: number;
    startY: number;
    mode: "replace" | "add" | "toggle";
  }>(null);
  const suppressStageClickRef = useRef(false);
  const pinnedNodeIdsRef = useRef(pinnedNodeIds);
  const selectedNodeIdsRef = useRef(selectedNodeIds);
  const currentProjectRef = useRef(currentProject);
  const clustersRef = useRef(clusters);
  const entitiesRef = useRef(entities);
  /** The graph the renderer shows: the store graph, or a derived copy with collapsed clusters. */
  const activeGraphRef = useRef<Graph>(graph);
  const fittedGraphRef = useRef<Graph | null>(null);

  useEffect(() => {
    pinnedNodeIdsRef.current = pinnedNodeIds;
  }, [pinnedNodeIds]);

  useEffect(() => {
    selectedNodeIdsRef.current = selectedNodeIds;
  }, [selectedNodeIds]);

  useEffect(() => {
    currentProjectRef.current = currentProject;
  }, [currentProject]);

  useEffect(() => {
    clustersRef.current = clusters;
    entitiesRef.current = entities;
    sigmaRef.current?.scheduleRender();
  }, [clusters, entities]);

  const collapsedClusters = useMemo<CollapsedClusterInput[]>(
    () =>
      clusters
        .filter((c) => c.collapsed)
        .map((c) => ({ id: c.id, name: c.name, color: c.color, memberIds: c.entity_ids })),
    [clusters],
  );
  const collapsedKey = JSON.stringify(collapsedClusters);
  const collapsedRef = useRef(collapsedClusters);
  useEffect(() => {
    collapsedRef.current = collapsedClusters;
  }, [collapsedClusters]);

  // Drag state refs (avoid re-renders during drag)
  const dragStateRef = useRef<{
    dragging: boolean;
    draggedNode: string | null;
    startX: number;
    startY: number;
    hasMoved: boolean;
    startGraphPointer: { x: number; y: number };
    initialNodePositions: Map<string, { x: number; y: number }>;
  }>({
    dragging: false,
    draggedNode: null,
    startX: 0,
    startY: 0,
    hasMoved: false,
    startGraphPointer: { x: 0, y: 0 },
    initialNodePositions: new Map(),
  });

  /** Halos + monochrome icons, redrawn after every Sigma frame on two plain canvases. */
  const drawOverlays = useCallback((renderer: Sigma, haloCanvas: HTMLCanvasElement, iconCanvas: HTMLCanvasElement) => {
    const { width, height } = renderer.getDimensions();
    if (!width || !height) return;
    const active = renderer.getGraph();
    const labelFont = renderer.getSetting("labelFont");

    const halo = prepareOverlayCanvas(haloCanvas, width, height);
    if (halo) {
      for (const cluster of clustersRef.current) {
        if (cluster.collapsed) continue;
        const nodes = liveMembers(cluster, (id) => active.hasNode(id))
          .map((id) => viewportNode(renderer, id))
          .filter((n): n is RenderedNode => n !== null);
        drawClusterHalo(halo, nodes, cluster.color, cluster.name, width, height, `600 11px ${labelFont}`);
      }
    }

    const icons = prepareOverlayCanvas(iconCanvas, width, height);
    if (!icons) return;
    const onReady = () => sigmaRef.current?.scheduleRender();
    active.forEachNode((node) => {
      const data = renderer.getNodeDisplayData(node) as
        | (ReturnType<Sigma["getNodeDisplayData"]> & { faded?: boolean })
        | undefined;
      if (!data || data.hidden) return;
      let iconName: string;
      if (isClusterNodeKey(node)) {
        iconName = "layers";
      } else {
        const entity = entitiesRef.current.get(node);
        if (!entity || getPersonNodeImage(entity)) return;
        iconName = entity.icon?.trim() || ENTITY_TYPE_META[entity.type]?.icon || "hash";
      }
      const point = renderer.framedGraphToViewport(data);
      const radius = renderer.scaleSize(data.size);
      if (radius < 5) return;
      if (point.x < -radius || point.y < -radius || point.x > width + radius || point.y > height + radius) return;
      const image = getNodeIcon(iconName, onReady);
      if (!image) return;
      const side = radius * 1.05;
      icons.globalAlpha = data.faded ? 0.25 : 1;
      icons.drawImage(image, point.x - side / 2, point.y - side / 2, side, side);
    });
    icons.globalAlpha = 1;
  }, []);

  const initSigma = useCallback(() => {
    if (!containerRef.current) return;

    // Clean up previous instance
    if (sigmaRef.current) {
      sigmaRef.current.kill();
      sigmaRef.current = null;
    }

    // Lay out first (ForceAtlas2 on unpinned nodes), then derive the display graph.
    if (graph.order > 1) {
      applyGraphLayout("force", graph, entities, {
        pinnedNodeIds: pinnedNodeIdsRef.current,
        target: "unpinned",
      });
    }
    const collapsed = collapsedRef.current;
    activeGraphRef.current = collapsed.length ? buildCollapsedGraph(graph, collapsed) : graph;

    // Initial colours only; the reducer effect below re-applies them when the theme changes.
    const palette = getGraphPalette(APP_THEME);
    const fontFamily = getComputedStyle(containerRef.current).fontFamily || "system-ui, sans-serif";
    const labelState: { labels: LabelBox[]; discs: LabelBox[] } = { labels: [], discs: [] };
    const renderer = new Sigma(activeGraphRef.current, containerRef.current, {
      renderEdgeLabels: true,
      defaultEdgeType: "arrow",
      defaultNodeType: "disc",
      nodeProgramClasses: { disc: NodeDiscProgram, circle: NodeDiscProgram },
      defaultDrawNodeHover: createNodeHoverDrawer(palette.selectedLabel),
      defaultDrawNodeLabel: createCollisionAwareLabelDrawer(labelState),
      defaultNodeColor: NODE_FILL,
      defaultEdgeColor: BASE_EDGE_COLOR,
      labelColor: { color: palette.label },
      labelFont: fontFamily,
      labelWeight: "500",
      labelSize: 12,
      labelRenderedSizeThreshold: 7,
      labelGridCellSize: 120,
      edgeLabelFont: fontFamily,
      edgeLabelSize: 11,
      edgeLabelWeight: "400",
      edgeLabelColor: { color: EDGE_LABEL_COLOR },
      enableEdgeEvents: true,
      // Sub-pixel WebGL lines alias into dots; 1.25 renders as a clean ~1px line.
      minEdgeThickness: 1.25,
      itemSizesReference: "screen",
      zIndex: true,
      // Room for cluster halos and their names around the outermost nodes.
      stagePadding: 48,
    });

    // Cluster halos under the edges; node icons above the nodes, under the mouse layer.
    const haloCanvas = renderer.createCanvas("clusterHalos", { beforeLayer: "edges" }) as HTMLCanvasElement;
    const iconCanvas = renderer.createCanvas("nodeIcons", { beforeLayer: "hovers" }) as HTMLCanvasElement;
    renderer.on("beforeRender", () => {
      labelState.labels = [];
      labelState.discs = [];
      const active = renderer.getGraph();
      if (active.order > LABEL_COLLISION_MAX_NODES) return;
      active.forEachNode((node) => {
        const n = viewportNode(renderer, node);
        if (!n) return;
        labelState.discs.push({ key: node, x1: n.x - n.size, y1: n.y - n.size, x2: n.x + n.size, y2: n.y + n.size });
      });
    });
    renderer.on("afterRender", () => drawOverlays(renderer, haloCanvas, iconCanvas));

    const storeGraph = graph;
    const membersOf = (clusterId: string) => {
      const cluster = clustersRef.current.find((c) => c.id === clusterId);
      return cluster ? liveMembers(cluster, (id) => storeGraph.hasNode(id)) : [];
    };

    // --- Node click ---
    renderer.on("clickNode", ({ node, event }) => {
      const ds = dragStateRef.current;
      // Don't fire click if we just finished dragging
      if (ds.hasMoved) return;
      const mouseEvent = event.original as MouseEvent;
      const additive =
        mouseEvent.ctrlKey || mouseEvent.metaKey || mouseEvent.shiftKey;
      const clusterId = clusterIdFromNodeKey(node);
      if (clusterId) {
        selectNodes(membersOf(clusterId), additive ? "add" : "replace");
        return;
      }
      selectNode(node, additive ? "toggle" : "replace");
    });

    // Double-click a collapsed cluster to expand it.
    renderer.on("doubleClickNode", ({ node, event }) => {
      const clusterId = clusterIdFromNodeKey(node);
      if (!clusterId) return;
      event.preventSigmaDefault();
      void setClusterCollapsed(clusterId, false);
    });

    renderer.on("enterNode", ({ node }) => setHoveredNodeId(node));
    renderer.on("leaveNode", () => setHoveredNodeId(null));

    // --- Edge click ---
    renderer.on("clickEdge", ({ edge }) => {
      if (isSyntheticEdgeKey(edge)) return;
      selectEdge(edge);
    });

    renderer.on("enterEdge", ({ edge }) => {
      setHoveredEdgeId(edge);
      if (wrapperRef.current) wrapperRef.current.style.cursor = "pointer";
    });

    renderer.on("leaveEdge", () => {
      setHoveredEdgeId(null);
      if (wrapperRef.current) wrapperRef.current.style.cursor = "default";
    });

    renderer.on("clickStage", () => {
      if (suppressStageClickRef.current) {
        suppressStageClickRef.current = false;
        return;
      }
      clearSelection();
    });

    // --- Node dragging ---
    renderer.on("downNode", ({ node, event }) => {
      // Only drag on left-click (button 0), ignore right-click
      if ((event.original as MouseEvent).button !== 0) return;

      if (pinnedNodeIdsRef.current.has(node)) return;

      const ds = dragStateRef.current;
      const active = renderer.getGraph();
      ds.dragging = true;
      ds.draggedNode = node;
      ds.hasMoved = false;
      ds.startX = event.x;
      ds.startY = event.y;
      ds.initialNodePositions = new Map();

      // A collapsed cluster drags its (hidden) members along.
      const clusterId = clusterIdFromNodeKey(node);
      const dragGroup = clusterId
        ? [node, ...membersOf(clusterId)]
        : selectedNodeIdsRef.current.size > 1 && selectedNodeIdsRef.current.has(node)
          ? [...selectedNodeIdsRef.current].filter(
              (groupNodeId) => !pinnedNodeIdsRef.current.has(groupNodeId),
            )
          : [node];
      ds.startGraphPointer = renderer.viewportToGraph(event);

      for (const groupNodeId of dragGroup) {
        const source = active.hasNode(groupNodeId) ? active : storeGraph.hasNode(groupNodeId) ? storeGraph : null;
        if (!source) continue;
        const attrs = source.getNodeAttributes(groupNodeId) as { x?: number; y?: number };
        ds.initialNodePositions.set(groupNodeId, {
          x: Number(attrs.x) || 0,
          y: Number(attrs.y) || 0,
        });
      }

      renderer.setCustomBBox(renderer.getBBox());

      // Disable camera on drag
      renderer.getCamera().disable();
    });

    renderer
      .getMouseCaptor()
      .on(
        "mousemovebody",
        (event: {
          x: number;
          y: number;
          preventSigmaDefault?: () => void;
          original?: Event;
        }) => {
        const ds = dragStateRef.current;
        if (!ds.dragging || !ds.draggedNode) return;

        event.preventSigmaDefault?.();
        event.original?.preventDefault?.();
        event.original?.stopPropagation?.();

        // Check if user has moved enough to count as drag
        const dx = event.x - ds.startX;
        const dy = event.y - ds.startY;
        if (!ds.hasMoved && Math.sqrt(dx * dx + dy * dy) > 3) {
          ds.hasMoved = true;
        }

        // Convert viewport coords to graph coords
        const pointerGraphPos = renderer.viewportToGraph(event);
        const delta = {
          x: pointerGraphPos.x - ds.startGraphPointer.x,
          y: pointerGraphPos.y - ds.startGraphPointer.y,
        };

        const active = renderer.getGraph();
        const targets = active === storeGraph ? [storeGraph] : [active, storeGraph];
        for (const [groupNodeId, initialPosition] of ds.initialNodePositions) {
          const x = initialPosition.x + delta.x;
          const y = initialPosition.y + delta.y;
          // Keep the store graph and the derived display graph in step.
          for (const target of targets) {
            if (!target.hasNode(groupNodeId)) continue;
            target.setNodeAttribute(groupNodeId, "x", x);
            target.setNodeAttribute(groupNodeId, "y", y);
          }
        }
      });

    renderer.getMouseCaptor().on("mouseup", () => {
      const ds = dragStateRef.current;
      if (ds.dragging && ds.hasMoved && currentProjectRef.current) {
        const entityIds = [...ds.initialNodePositions.keys()].filter(
          (nodeId) => !isClusterNodeKey(nodeId) && storeGraph.hasNode(nodeId),
        );
        const positionsBefore = Object.fromEntries(
          entityIds.map((nodeId) => [nodeId, ds.initialNodePositions.get(nodeId)!]),
        );
        const positionsAfter = Object.fromEntries(
          entityIds.map((nodeId) => {
            const attrs = storeGraph.getNodeAttributes(nodeId) as { x?: number; y?: number };
            return [nodeId, { x: Number(attrs.x) || 0, y: Number(attrs.y) || 0 }];
          }),
        );
        recordNodeMove(currentProjectRef.current.id, positionsBefore, positionsAfter);
      }
      ds.dragging = false;
      ds.draggedNode = null;
      ds.startGraphPointer = { x: 0, y: 0 };
      ds.initialNodePositions = new Map();

      renderer.setCustomBBox(null);

      // Re-enable camera
      renderer.getCamera().enable();
    });

    // --- Right-click: emit custom event for context menu ---
    renderer.on("rightClickNode", ({ node, event }) => {
      event.original.preventDefault();
      const domEvent = event.original as MouseEvent;
      const clusterId = clusterIdFromNodeKey(node);
      window.dispatchEvent(
        new CustomEvent("ogi-context-menu", {
          detail: {
            type: clusterId ? "cluster" : "node",
            id: clusterId ?? node,
            x: domEvent.clientX,
            y: domEvent.clientY,
          },
        }),
      );
    });

    renderer.on("rightClickEdge", ({ edge, event }) => {
      event.original.preventDefault();
      if (isSyntheticEdgeKey(edge)) return;
      const domEvent = event.original as MouseEvent;
      window.dispatchEvent(
        new CustomEvent("ogi-context-menu", {
          detail: {
            type: "edge",
            id: edge,
            x: domEvent.clientX,
            y: domEvent.clientY,
          },
        }),
      );
    });

    renderer.on("rightClickStage", ({ event }) => {
      event.original.preventDefault();
      const domEvent = event.original as MouseEvent;
      window.dispatchEvent(
        new CustomEvent("ogi-context-menu", {
          detail: {
            type: "stage",
            id: null,
            x: domEvent.clientX,
            y: domEvent.clientY,
          },
        }),
      );
    });

    sigmaRef.current = renderer;

    // First render of a freshly loaded graph: fit it above the floating dock.
    if (fittedGraphRef.current !== graph && graph.order > 0) {
      fittedGraphRef.current = graph;
      renderer.refresh();
      fitGraphToView(renderer, { duration: 0 });
    }
  }, [
    graph,
    entities,
    selectNode,
    selectNodes,
    clearSelection,
    selectEdge,
    recordNodeMove,
    drawOverlays,
    setClusterCollapsed,
  ]);

  useEffect(() => {
    initSigma();
    return () => {
      if (sigmaRef.current) {
        sigmaRef.current.kill();
        sigmaRef.current = null;
      }
    };
  }, [initSigma]);

  // Collapsed clusters: render a derived graph (one node per collapsed cluster, edges
  // re-routed) so the store graph is never modified. Rebuilt when the store graph changes.
  useEffect(() => {
    const collapsed = JSON.parse(collapsedKey) as CollapsedClusterInput[];
    const apply = () => {
      const next = collapsed.length ? buildCollapsedGraph(graph, collapsed) : graph;
      activeGraphRef.current = next;
      const renderer = sigmaRef.current;
      if (renderer && renderer.getGraph() !== next) renderer.setGraph(next);
    };
    apply();
    if (!collapsed.length) return;

    let frame = 0;
    const schedule = () => {
      if (dragStateRef.current.dragging || frame) return;
      frame = window.requestAnimationFrame(() => {
        frame = 0;
        apply();
      });
    };
    const events = [
      "nodeAdded",
      "nodeDropped",
      "edgeAdded",
      "edgeDropped",
      "cleared",
      "edgesCleared",
      "nodeAttributesUpdated",
      "eachNodeAttributesUpdated",
    ] as const;
    events.forEach((name) => graph.on(name, schedule));
    return () => {
      events.forEach((name) => graph.off(name, schedule));
      if (frame) window.cancelAnimationFrame(frame);
    };
  }, [graph, collapsedKey, initSigma]);

  // Cave: the canvas also resizes when side panels open/close or are dragged,
  // not only on window resize (which is all Sigma listens to).
  useEffect(() => {
    const el = containerRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => sigmaRef.current?.refresh());
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  // Unified node/edge reducer — handles selection highlight + overlays (search, analysis).
  // GraphCanvas is the sole owner of nodeReducer/edgeReducer to prevent competing overwrites.
  useEffect(() => {
    if (!sigmaRef.current) return;
    const renderer = sigmaRef.current;
    const palette = getGraphPalette(resolvedTheme);
    renderer.setSetting("labelColor", { color: palette.label });
    renderer.setSetting("defaultDrawNodeHover", createNodeHoverDrawer(palette.selectedLabel));

    const faded = <T extends { borderColor?: string }>(data: T) => ({
      ...data,
      color: withAlpha(NODE_FILL, FADED_ALPHA),
      borderColor: withAlpha(data.borderColor ?? NODE_BORDER, FADED_ALPHA),
      label: "",
      faded: true,
    });

    renderer.setSetting("nodeReducer", (node, storedData) => {
      const attrs = storedData as typeof storedData & {
        collapsedInto?: string;
        isCluster?: boolean;
        clusterId?: string;
        clusterColor?: string;
      };
      if (attrs.collapsedInto) return { ...storedData, hidden: true, label: "" };

      // Collapsed cluster node: cluster-colour ring, white when its members are selected.
      if (attrs.isCluster && attrs.clusterId) {
        const cluster = clustersRef.current.find((c) => c.id === attrs.clusterId);
        const members = cluster ? cluster.entity_ids.filter((id) => graph.hasNode(id)) : [];
        const allSelected = members.length > 0 && members.every((id) => selectedNodeIds.has(id));
        return {
          ...storedData,
          color: NODE_FILL,
          borderColor: allSelected ? NODE_SELECTED_BORDER : attrs.clusterColor,
          borderSize: allSelected ? NODE_SELECTED_BORDER_WIDTH : CLUSTER_BORDER_WIDTH,
          dashed: 0,
          zIndex: 1,
          forceLabel: true,
        };
      }

      if (hiddenNodeIds.has(node)) {
        return { ...storedData, hidden: true, label: "" };
      }

      const entity = entities.get(node);
      const selected = selectedNodeIds.has(node);
      const ring = nodeRingStyle({
        confidence: entity?.confidence ?? null,
        selected,
        hovered: node === hoveredNodeId,
      });
      let data: Partial<NodeDisplayData> & Record<string, unknown> & { borderColor?: string } = {
        ...storedData,
        color: NODE_FILL,
        ...ring,
      };

      if (pinnedNodeIds.has(node)) {
        data = {
          ...data,
          zIndex: Math.max((data.zIndex as number | undefined) ?? 0, 1),
          highlighted: true,
          highlightedLabelColor: palette.pinnedLabel.color,
          highlightedLabelBackground: palette.pinnedLabel.background,
        };
      }

      if (connectionDraft.sourceId === node) {
        data = {
          ...data,
          zIndex: Math.max((data.zIndex as number | undefined) ?? 0, 2),
          highlighted: true,
          highlightedLabelColor: palette.connectionLabel.color,
          highlightedLabelBackground: palette.connectionLabel.background,
        };
      }

      // 1. Overlay takes priority when active
      if (nodeOverlay) {
        if (nodeOverlay.type === "search") {
          if (nodeOverlay.matchIds.size > 0) {
            if (node === nodeOverlay.focusId) {
              return {
                ...data,
                highlighted: true,
                zIndex: 2,
                size: (data.size ?? 8) + 4,
                borderColor: NODE_SELECTED_BORDER,
                borderSize: NODE_SELECTED_BORDER_WIDTH,
                highlightedLabelColor: palette.selectedLabel.color,
                highlightedLabelBackground: palette.selectedLabel.background,
              };
            }
            if (nodeOverlay.matchIds.has(node)) {
              return {
                ...data,
                highlighted: true,
                zIndex: 1,
                highlightedLabelColor: palette.selectedLabel.color,
                highlightedLabelBackground: palette.selectedLabel.background,
              };
            }
            return faded(data);
          }
          // Search active but no matches — pass through to selection
        }
        if (nodeOverlay.type === "analysis-scores") {
          const score = nodeOverlay.scores[node] ?? 0;
          const normalized = score / nodeOverlay.maxScore;
          return { ...data, size: 6 + normalized * 20 };
        }
        if (nodeOverlay.type === "analysis-communities") {
          // Community colour on the ring: the fill stays neutral.
          return { ...data, borderColor: nodeOverlay.colors[node] ?? data.borderColor, borderSize: 2.5 };
        }
      }

      // 2. Selection highlight
      if (selectedNodeIds.size > 0) {
        if (selected) {
          return {
            ...data,
            highlighted: true,
            zIndex: 2,
            highlightedLabelColor: palette.selectedLabel.color,
            highlightedLabelBackground: palette.selectedLabel.background,
          };
        }
        if (declutterState.fadeUnselected) {
          return faded(data);
        }
      }

      return data;
    });

    renderer.setSetting("edgeReducer", (edge, data) => {
      const active = renderer.getGraph();
      const src = active.source(edge);
      const tgt = active.target(edge);
      const synthetic = Boolean((data as { synthetic?: boolean }).synthetic);
      if (
        (!synthetic && hiddenEdgeIds.has(edge)) ||
        hiddenNodeIds.has(src) ||
        hiddenNodeIds.has(tgt) ||
        active.getNodeAttribute(src, "collapsedInto") ||
        active.getNodeAttribute(tgt, "collapsedInto")
      ) {
        return { ...data, hidden: true };
      }

      if (
        selectedNodeIds.size > 0 &&
        declutterState.fadeUnselected &&
        !nodeOverlay &&
        !(selectedNodeIds.has(src) || selectedNodeIds.has(tgt))
      ) {
        return { ...data, hidden: true };
      }

      const model = synthetic ? undefined : edges.get(edge);
      // Step 6 entity resolution: thicker edge when its two ends are a strong match
      // (or when the graph attribute / edge property says so).
      const strong =
        strongPairs.has(pairKey(src, tgt)) ||
        Boolean((data as { strong?: boolean }).strong ?? model?.properties?.strong === true);
      const selected = selectedEdgeId === edge;
      const hovered = hoveredEdgeId === edge;
      const style = edgeStyle({ confidence: model?.confidence ?? null, strong, hovered, selected });
      // Labels on hover only: the edge itself, or an edge of the hovered/selected node.
      const showLabel = isEdgeLabelVisible({
        edgeId: edge,
        source: src,
        target: tgt,
        hoveredEdgeId,
        selectedEdgeId,
        hoveredNodeId,
        selectedNodeIds,
      });
      return {
        ...data,
        color: style.color,
        size: style.size,
        label: showLabel ? data.label : "",
        zIndex: selected ? 3 : hovered ? 2 : 0,
      };
    });

    renderer.refresh();
  }, [
    selectedNodeIds,
    selectedEdgeId,
    hoveredEdgeId,
    hoveredNodeId,
    hiddenNodeIds,
    hiddenEdgeIds,
    pinnedNodeIds,
    nodeOverlay,
    declutterState,
    graph,
    entities,
    edges,
    clusters,
    strongPairs,
    connectionDraft,
    resolvedTheme,
    collapsedKey,
    initSigma,
  ]);

  // Expose sigma ref for zoom controls and context menu
  useEffect(() => {
    setSigmaRef(sigmaRef.current);
    return () => setSigmaRef(null);
  });

  const handleExportGraphImage = useCallback(async () => {
    const backgroundColor = wrapperRef.current
      ? getComputedStyle(wrapperRef.current).backgroundColor || "#0b1020"
      : "#0b1020";
    const { exportGraphImage } = await import("../lib/exportGraphImage");
    await exportGraphImage({
      graph,
      entities,
      hiddenNodeIds,
      hiddenEdgeIds,
      projectName: currentProject?.name ?? "graph",
      backgroundColor,
      palette: getGraphPalette(APP_THEME),
    });
  }, [currentProject?.name, entities, graph, hiddenEdgeIds, hiddenNodeIds]);

  useEffect(() => {
    setGraphExportHandler(handleExportGraphImage);
    return () => setGraphExportHandler(null);
  }, [handleExportGraphImage]);

  const updateImageOverlays = useCallback(() => {
    const renderer = sigmaRef.current;
    const container = wrapperRef.current;
    if (!renderer || !container) return;

    const width = container.clientWidth;
    const height = container.clientHeight;
    const overlays: NodeImageOverlay[] = [];

    for (const entity of entities.values()) {
      const imageUrl = getPersonNodeImage(entity);
      if (!imageUrl) continue;
      const rendered = viewportNode(renderer, entity.id);
      if (!rendered) continue;
      if (rendered.x < -30 || rendered.y < -30 || rendered.x > width + 30 || rendered.y > height + 30) continue;
      overlays.push({
        id: entity.id,
        x: rendered.x,
        y: rendered.y,
        size: Math.max(18, rendered.size * 2 - 3),
        imageUrl,
        projectId: entity.project_id,
      });
    }

    setImageOverlays((current) => (current.length === 0 && overlays.length === 0 ? current : overlays));
  }, [entities]);

  useEffect(() => {
    const renderer = sigmaRef.current;
    if (!renderer) return;

    const refreshDomImages = () => window.requestAnimationFrame(updateImageOverlays);
    const camera = renderer.getCamera();

    renderer.on("afterRender", refreshDomImages);
    camera.on("updated", refreshDomImages);
    window.addEventListener("resize", refreshDomImages);
    refreshDomImages();

    return () => {
      renderer.off("afterRender", refreshDomImages);
      camera.off("updated", refreshDomImages);
      window.removeEventListener("resize", refreshDomImages);
    };
  }, [updateImageOverlays, initSigma]);

  const handleMouseDownCapture = (event: React.MouseEvent<HTMLDivElement>) => {
    if (!wrapperRef.current || event.button !== 0) return;
    const isModifier = event.shiftKey || event.ctrlKey || event.metaKey;
    if (!isModifier) return;
    const rect = wrapperRef.current.getBoundingClientRect();
    const startX = event.clientX - rect.left;
    const startY = event.clientY - rect.top;
    selectionStateRef.current = {
      startX,
      startY,
      mode: event.ctrlKey || event.metaKey ? "toggle" : "add",
    };
    setSelectionBox({ startX, startY, x: startX, y: startY });
    sigmaRef.current?.getCamera().disable();
    event.preventDefault();
    event.stopPropagation();
  };

  useEffect(() => {
    if (!selectionBox || !wrapperRef.current) return;

    const handleMove = (event: MouseEvent) => {
      const rect = wrapperRef.current?.getBoundingClientRect();
      if (!rect || !selectionStateRef.current) return;
      setSelectionBox((current) =>
        current
          ? {
              ...current,
              x: event.clientX - rect.left,
              y: event.clientY - rect.top,
            }
          : current,
      );
    };

    const handleUp = () => {
      const box = selectionBox;
      const state = selectionStateRef.current;
      const renderer = sigmaRef.current;
      if (box && state && renderer) {
        const minX = Math.min(box.startX, box.x);
        const maxX = Math.max(box.startX, box.x);
        const minY = Math.min(box.startY, box.y);
        const maxY = Math.max(box.startY, box.y);
        const selected: string[] = [];
        renderer.getGraph().forEachNode((node, attrs) => {
          if (hiddenNodeIds.has(node) || attrs.collapsedInto) return;
          const viewport = renderer.graphToViewport({
            x: Number(attrs.x) || 0,
            y: Number(attrs.y) || 0,
          });
          if (
            viewport.x >= minX &&
            viewport.x <= maxX &&
            viewport.y >= minY &&
            viewport.y <= maxY
          ) {
            const clusterId = clusterIdFromNodeKey(node);
            if (clusterId) {
              const cluster = clustersRef.current.find((c) => c.id === clusterId);
              if (cluster) selected.push(...liveMembers(cluster, (id) => graph.hasNode(id)));
            } else {
              selected.push(node);
            }
          }
        });
        if (selected.length > 0) {
          suppressStageClickRef.current = true;
          selectNodes(selected, state.mode);
        } else if (state.mode === "add") {
          suppressStageClickRef.current = true;
          clearSelection();
        }
      }
      selectionStateRef.current = null;
      setSelectionBox(null);
      sigmaRef.current?.getCamera().enable();
    };

    window.addEventListener("mousemove", handleMove);
    window.addEventListener("mouseup", handleUp);
    return () => {
      window.removeEventListener("mousemove", handleMove);
      window.removeEventListener("mouseup", handleUp);
    };
  }, [selectionBox, graph, hiddenNodeIds, selectNodes, clearSelection]);

  return (
    <div
      ref={wrapperRef}
      className="relative w-full h-full bg-bg"
      style={{ minHeight: "400px" }}
      onMouseDownCapture={handleMouseDownCapture}
    >
      <div ref={containerRef} className="absolute inset-0 font-sans" />
      <div className="pointer-events-none absolute inset-0 z-[30]">
        {imageOverlays.map((overlay) => (
          <div
            key={overlay.id}
            className="absolute"
            style={{
              left: overlay.x,
              top: overlay.y,
              width: overlay.size,
              height: overlay.size,
              transform: "translate(-50%, -50%)",
            }}
          >
            <ProtectedMediaImage
              projectId={overlay.projectId}
              entityId={overlay.id}
              src={overlay.imageUrl}
              className="h-full w-full rounded-full object-cover"
            />
          </div>
        ))}
      </div>
      {selectionBox && (
        <div
          className="pointer-events-none absolute border border-foreground/50 bg-foreground/5"
          style={{
            left: Math.min(selectionBox.startX, selectionBox.x),
            top: Math.min(selectionBox.startY, selectionBox.y),
            width: Math.abs(selectionBox.x - selectionBox.startX),
            height: Math.abs(selectionBox.y - selectionBox.startY),
          }}
        />
      )}
    </div>
  );
}
