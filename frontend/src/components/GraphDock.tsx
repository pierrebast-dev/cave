import { useState, useEffect } from "react";
import {
  LayoutGrid,
  Wand2,
  ZoomIn,
  ZoomOut,
  Focus,
  Lock,
  Unlock,
  EyeOff,
  Eye,
  Tags,
  Trash2,
  Play,
  RotateCcw,
  Layers,
  ScanSearch,
} from "lucide-react";
import { useProjectStore } from "../stores/projectStore";
import { useGraphStore } from "../stores/graphStore";
import { getSigmaRef } from "../stores/sigmaRef";
import {
  applyGraphLayout,
  DEFAULT_GRAPH_LAYOUT,
  GRAPH_LAYOUT_OPTIONS,
  type GraphLayoutPreset,
} from "../lib/graphLayouts";
import { api } from "../api/client";
import type { TransformInfo } from "../types/transform";
import { toast } from "sonner";
import { useTransformJobStore } from "../stores/transformJobStore";
import { useUIStore } from "../stores/uiStore";
import { useClusterStore } from "../stores/clusterStore";
import { useResolutionStore } from "../stores/resolutionStore";
import { fitGraphToView } from "../lib/graphCamera";
import { addToCluster, groupSelection } from "../lib/clusterActions";

/**
 * Floating graph dock (bottom-center). Former OGI top toolbar: navigation,
 * undo/redo, view switch and API keys moved to the header and ⌘K; the graph
 * tools stay here unchanged. Restyled with shadcn in step 4.
 */
export function GraphDock() {
  const { currentProject } = useProjectStore();
  const {
    graph,
    entities,
    edges,
    persistPositions,
    selectedNodeId,
    selectedNodeIds,
    selectedEdgeId,
    pinnedNodeIds,
    manualHiddenNodeIds,
    manualHiddenEdgeIds,
    declutterState,
    searchQuery,
    pinSelected,
    unpinSelected,
    pinVisible,
    unpinAll,
    hideSelected,
    unhideAll,
    unhideNode,
    unhideEdge,
    setFocusMode,
    setFadeUnselected,
    setHideIsolates,
    setHideLowDegree,
    clearDeclutterState,
  } = useGraphStore();
  const submitJob = useTransformJobStore((s) => s.submitJob);
  const requestDelete = useUIStore((s) => s.requestDelete);
  const clusters = useClusterStore((s) => s.clusters);
  const openMatches = useResolutionStore((s) => s.setDialogOpen);
  const matchCount = useResolutionStore((s) => s.matches.length);
  const [showHiddenItems, setShowHiddenItems] = useState(false);
  const [showDeclutter, setShowDeclutter] = useState(false);
  const [showBulkActions, setShowBulkActions] = useState(false);
  const [showBulkTransforms, setShowBulkTransforms] = useState(false);
  const [allTransforms, setAllTransforms] = useState<TransformInfo[]>([]);
  const [bulkRunning, setBulkRunning] = useState<string | null>(null);
  const [selectedLayout, setSelectedLayout] =
    useState<GraphLayoutPreset>(DEFAULT_GRAPH_LAYOUT);

  const applySelectedLayout = () => {
    if (graph.order < 2) return;
    applyGraphLayout(selectedLayout, graph, entities, {
      pinnedNodeIds,
      target: "unpinned",
    });
    if (currentProject) persistPositions(currentProject.id);
    getSigmaRef()?.refresh();
    fitGraphToView(getSigmaRef());
  };

  const handleResetLayout = () => {
    if (!currentProject || graph.order < 2) return;
    unpinAll(currentProject.id);
    applyGraphLayout(selectedLayout, graph, entities, { target: "all" });
    persistPositions(currentProject.id);
    getSigmaRef()?.refresh();
    fitGraphToView(getSigmaRef());
  };

  const handleZoomIn = () =>
    getSigmaRef()?.getCamera().animatedZoom({ duration: 200 });
  const handleZoomOut = () =>
    getSigmaRef()?.getCamera().animatedUnzoom({ duration: 200 });
  const handleFit = () => fitGraphToView(getSigmaRef());
  const hiddenEntities = [...manualHiddenNodeIds]
    .map((id) => entities.get(id))
    .filter((entity): entity is NonNullable<typeof entity> => Boolean(entity));
  const hiddenEdges = [...manualHiddenEdgeIds]
    .map((id) => edges.get(id))
    .filter((edge): edge is NonNullable<typeof edge> => Boolean(edge));
  const hasSelection = Boolean(selectedNodeId || selectedEdgeId);
  const selectedEntities = [...selectedNodeIds]
    .map((id) => entities.get(id))
    .filter((entity): entity is NonNullable<typeof entity> => Boolean(entity));
  const applicableBulkTransforms = allTransforms
    .map((transform) => ({
      transform,
      count: selectedEntities.filter((entity) =>
        transform.input_types.includes(entity.type),
      ).length,
    }))
    .filter((item) => item.count > 0);
  const selectedPinnedCount = selectedEntities.filter((entity) =>
    pinnedNodeIds.has(entity.id),
  ).length;
  const hasActiveDeclutter =
    declutterState.focusMode !== "none" ||
    declutterState.fadeUnselected ||
    declutterState.hideIsolates ||
    declutterState.hideLowDegree;
  const canUseSelectionFocus = selectedNodeIds.size > 0;

  useEffect(() => {
    if (!showBulkTransforms || allTransforms.length > 0) return;
    api.transforms
      .list()
      .then(setAllTransforms)
      .catch(() => setAllTransforms([]));
  }, [showBulkTransforms, allTransforms.length]);

  // Deletion goes through the shared confirmation dialog (DeleteConfirmDialog).
  const handleBulkDelete = () => {
    if (selectedEntities.length === 0) return;
    requestDelete(selectedEntities.map((entity) => entity.id));
    setShowBulkActions(false);
  };

  const handleBulkTag = async () => {
    if (!currentProject || selectedEntities.length === 0) return;
    const tag = window.prompt("Tag to add to selected entities:");
    if (!tag) return;
    const normalized = tag.trim();
    if (!normalized) return;
    const nextEntities = new Map(useGraphStore.getState().entities);
    for (const entity of selectedEntities) {
      const nextTags = [...new Set([...entity.tags, normalized])];
      const updated = await api.entities.update(currentProject.id, entity.id, {
        tags: nextTags,
      });
      nextEntities.set(entity.id, updated);
    }
    useGraphStore.setState({ entities: nextEntities });
    toast.success(
      `Added tag to ${selectedEntities.length} selected entit${selectedEntities.length === 1 ? "y" : "ies"}`,
    );
    setShowBulkActions(false);
  };

  const handleBulkTransform = async (transform: TransformInfo) => {
    if (!currentProject) return;
    const applicable = selectedEntities.filter((entity) =>
      transform.input_types.includes(entity.type),
    );
    if (applicable.length === 0) return;
    if (
      applicable.length > 25 &&
      !window.confirm(
        `Queue ${applicable.length} runs for ${transform.display_name}?`,
      )
    )
      return;
    setBulkRunning(transform.name);
    try {
      for (const entity of applicable) {
        const run = await api.transforms.run(
          transform.name,
          entity.id,
          currentProject.id,
        );
        submitJob(run);
      }
      toast.success(
        `Queued ${applicable.length} run${applicable.length === 1 ? "" : "s"} for ${transform.display_name}`,
      );
      setShowBulkTransforms(false);
      setShowBulkActions(false);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      toast.error(`Bulk transform failed: ${msg}`);
    } finally {
      setBulkRunning(null);
    }
  };

  return (
    <div
      role="toolbar"
      aria-label="Graph tools"
      className="surface-float absolute bottom-4 left-1/2 z-20 flex -translate-x-1/2 items-center gap-1 rounded-xl px-2 py-1.5"
    >
      <>
          {/* Zoom controls */}
          <button
            onClick={handleZoomIn}
            className="p-1.5 text-text-muted hover:text-text hover:bg-surface-hover rounded"
            title="Zoom in (+)"
          >
            <ZoomIn size={14} />
          </button>
          <button
            onClick={handleZoomOut}
            className="p-1.5 text-text-muted hover:text-text hover:bg-surface-hover rounded"
            title="Zoom out (-)"
          >
            <ZoomOut size={14} />
          </button>
          <button
            onClick={handleFit}
            className="p-1.5 text-text-muted hover:text-text hover:bg-surface-hover rounded"
            title="Fit to screen (0)"
          >
            <Focus size={14} />
          </button>
          {/* Step 6: entity resolution */}
          <button
            onClick={() => openMatches(true)}
            className="relative p-1.5 text-text-muted hover:text-text hover:bg-surface-hover rounded"
            title="Find matches (duplicates, shared attributes)"
            aria-label="Find matches"
          >
            <ScanSearch size={14} />
            {matchCount > 0 && (
              <span className="absolute -right-0.5 -top-0.5 min-w-3.5 rounded-full bg-foreground px-0.5 text-center font-mono text-[9px] leading-3.5 text-background">
                {matchCount > 99 ? "99+" : matchCount}
              </span>
            )}
          </button>

          <div className="w-px h-4 bg-border" />

          {/* Layout controls */}
          <div className="flex items-center gap-1 rounded border border-border bg-bg px-1 py-0.5">
            <LayoutGrid size={12} className="text-text-muted" />
            <select
              value={selectedLayout}
              onChange={(e) =>
                setSelectedLayout(e.target.value as GraphLayoutPreset)
              }
              className="bg-transparent text-[11px] text-text focus:outline-none"
              title="Choose layout preset"
            >
              {GRAPH_LAYOUT_OPTIONS.map((option) => (
                <option
                  key={option.id}
                  value={option.id}
                  className="bg-surface text-text"
                >
                  {option.label}
                </option>
              ))}
            </select>
            <button
              onClick={applySelectedLayout}
              className="p-1 text-text-muted hover:text-text hover:bg-surface-hover rounded"
              title={
                GRAPH_LAYOUT_OPTIONS.find(
                  (option) => option.id === selectedLayout,
                )?.description ?? "Apply layout"
              }
            >
              <Wand2 size={12} />
            </button>
                          <button
                onClick={handleResetLayout}
                className="p-1 text-text-muted hover:text-text hover:bg-surface-hover rounded"
                title="Reset layout and clear pins"
              >
                <RotateCcw size={12} />
              </button>
          </div>

          <div className="w-px h-4 bg-border" />

                      <>
              {selectedNodeIds.size > 0 && (
                <div className="relative">
                  <button
                    onClick={() => setShowBulkActions((open) => !open)}
                    className="flex items-center gap-1 px-2 py-1 text-xs text-text-muted hover:text-text hover:bg-surface-hover rounded"
                    title="Bulk actions"
                  >
                    <Tags size={12} />
                    Bulk
                  </button>
                  {showBulkActions && (
                    <div className="absolute right-0 bottom-11 z-50 w-64 rounded border border-border bg-surface shadow-lg p-2 space-y-1">
                      <div className="text-[11px] text-text-muted px-1 pb-1">
                        {selectedNodeIds.size} selected entit
                        {selectedNodeIds.size === 1 ? "y" : "ies"}
                      </div>
                      <button
                        onClick={() =>
                          currentProject && pinSelected(currentProject.id)
                        }
                        className="w-full flex items-center gap-2 rounded px-2 py-1.5 text-xs text-text hover:bg-surface-hover"
                      >
                        <Lock size={12} />
                        Pin selected
                      </button>
                      <button
                        onClick={() =>
                          currentProject && unpinSelected(currentProject.id)
                        }
                        disabled={selectedPinnedCount === 0}
                        className="w-full flex items-center gap-2 rounded px-2 py-1.5 text-xs text-text hover:bg-surface-hover disabled:opacity-50"
                      >
                        <Unlock size={12} />
                        Unpin selected
                      </button>
                      <button
                        onClick={() =>
                          currentProject && hideSelected(currentProject.id)
                        }
                        className="w-full flex items-center gap-2 rounded px-2 py-1.5 text-xs text-text hover:bg-surface-hover"
                      >
                        <EyeOff size={12} />
                        Hide selected
                      </button>
                      <button
                        onClick={() => {
                          setShowBulkActions(false);
                          groupSelection();
                        }}
                        className="w-full flex items-center gap-2 rounded px-2 py-1.5 text-xs text-text hover:bg-surface-hover"
                      >
                        <Layers size={12} />
                        Group selection…
                      </button>
                      {clusters.length > 0 && (
                        <div className="flex flex-wrap gap-1 px-2 pb-1">
                          {clusters.map((cluster) => (
                            <button
                              key={cluster.id}
                              onClick={() => {
                                setShowBulkActions(false);
                                void addToCluster(cluster.id, [...selectedNodeIds]);
                              }}
                              className="flex max-w-full items-center gap-1 rounded-full border border-border px-2 py-0.5 text-[11px] text-text-muted hover:bg-surface-hover hover:text-text"
                              title={`Add selection to ${cluster.name}`}
                            >
                              <span className="size-2 shrink-0 rounded-full" style={{ backgroundColor: cluster.color }} />
                              <span className="truncate">{cluster.name}</span>
                            </button>
                          ))}
                        </div>
                      )}
                      <button
                        onClick={handleBulkTag}
                        className="w-full flex items-center gap-2 rounded px-2 py-1.5 text-xs text-text hover:bg-surface-hover"
                      >
                        <Tags size={12} />
                        Add tag
                      </button>
                      <button
                        onClick={() => setShowBulkTransforms((open) => !open)}
                        className="w-full flex items-center gap-2 rounded px-2 py-1.5 text-xs text-text hover:bg-surface-hover"
                      >
                        <Play size={12} />
                        Run transform...
                      </button>
                      {showBulkTransforms && (
                        <div className="max-h-56 overflow-auto rounded bg-bg p-1 space-y-1">
                          {applicableBulkTransforms.length === 0 ? (
                            <div className="px-2 py-1 text-[11px] text-text-muted">
                              No shared transforms for this selection.
                            </div>
                          ) : (
                            applicableBulkTransforms.map(
                              ({ transform, count }) => (
                                <button
                                  key={transform.name}
                                  onClick={() => handleBulkTransform(transform)}
                                  disabled={bulkRunning !== null}
                                  className="w-full rounded px-2 py-1.5 text-left text-xs text-text hover:bg-surface-hover disabled:opacity-50"
                                >
                                  {bulkRunning === transform.name
                                    ? "Queuing..."
                                    : transform.display_name}
                                  <div className="text-[10px] text-text-muted">
                                    {count} selected nodes
                                  </div>
                                </button>
                              ),
                            )
                          )}
                        </div>
                      )}
                      <div className="border-t border-border my-1" />
                      <button
                        onClick={handleBulkDelete}
                        className="w-full flex items-center gap-2 rounded px-2 py-1.5 text-xs text-danger hover:bg-surface-hover"
                      >
                        <Trash2 size={12} />
                        Delete selected
                      </button>
                    </div>
                  )}
                </div>
              )}

              <button
                onClick={() =>
                  currentProject && hideSelected(currentProject.id)
                }
                disabled={!currentProject || !hasSelection}
                className="p-1.5 text-text-muted hover:text-text hover:bg-surface-hover rounded disabled:opacity-30 disabled:cursor-default"
                title="Hide selected item"
              >
                <EyeOff size={14} />
              </button>
              <button
                onClick={() => currentProject && pinVisible(currentProject.id)}
                disabled={!currentProject || entities.size === 0}
                className="p-1.5 text-text-muted hover:text-text hover:bg-surface-hover rounded disabled:opacity-30 disabled:cursor-default"
                title="Lock current positions"
              >
                <Lock size={14} />
              </button>

              <div className="relative">
                <button
                  onClick={() => setShowDeclutter((open) => !open)}
                  className={`flex items-center gap-1 px-2 py-1 text-xs rounded ${
                    hasActiveDeclutter
                      ? "text-action bg-surface-hover"
                      : "text-text-muted hover:text-text hover:bg-surface-hover"
                  }`}
                  title="Focus and declutter tools"
                >
                  <Focus size={12} />
                  Focus
                </button>
                {showDeclutter && currentProject && (
                  <div className="absolute right-0 bottom-11 z-50 w-72 rounded border border-border bg-surface shadow-lg p-2 space-y-2">
                    <div className="flex items-center justify-between">
                      <div>
                        <div className="text-xs font-medium text-text">
                          Focus & Declutter
                        </div>
                        <div className="text-[10px] text-text-muted">
                          Reversible view modes for crowded graphs
                        </div>
                      </div>
                      <button
                        onClick={() => clearDeclutterState(currentProject.id)}
                        disabled={!hasActiveDeclutter}
                        className="text-[11px] text-action disabled:opacity-40"
                      >
                        Clear
                      </button>
                    </div>

                    <div className="space-y-1">
                      <div className="px-1 text-[10px] uppercase tracking-wide text-text-muted">
                        Focus
                      </div>
                      <button
                        onClick={() =>
                          setFocusMode(currentProject.id, "selection")
                        }
                        disabled={!canUseSelectionFocus}
                        className={`w-full rounded px-2 py-1.5 text-left text-xs ${
                          declutterState.focusMode === "selection"
                            ? "bg-action/15 text-action"
                            : "text-text hover:bg-surface-hover"
                        } disabled:opacity-40`}
                      >
                        Focus on selection
                      </button>
                      <button
                        onClick={() =>
                          setFocusMode(currentProject.id, "neighbors-1")
                        }
                        disabled={!canUseSelectionFocus}
                        className={`w-full rounded px-2 py-1.5 text-left text-xs ${
                          declutterState.focusMode === "neighbors-1"
                            ? "bg-action/15 text-action"
                            : "text-text hover:bg-surface-hover"
                        } disabled:opacity-40`}
                      >
                        Show 1-hop neighborhood
                      </button>
                      <button
                        onClick={() =>
                          setFocusMode(currentProject.id, "neighbors-2")
                        }
                        disabled={!canUseSelectionFocus}
                        className={`w-full rounded px-2 py-1.5 text-left text-xs ${
                          declutterState.focusMode === "neighbors-2"
                            ? "bg-action/15 text-action"
                            : "text-text hover:bg-surface-hover"
                        } disabled:opacity-40`}
                      >
                        Show 2-hop neighborhood
                      </button>
                      <button
                        onClick={() =>
                          setFocusMode(currentProject.id, "search")
                        }
                        disabled={!searchQuery.trim()}
                        className={`w-full rounded px-2 py-1.5 text-left text-xs ${
                          declutterState.focusMode === "search"
                            ? "bg-action/15 text-action"
                            : "text-text hover:bg-surface-hover"
                        } disabled:opacity-40`}
                      >
                        Show only current search hits
                      </button>
                    </div>

                    <div className="border-t border-border pt-2 space-y-1">
                      <div className="px-1 text-[10px] uppercase tracking-wide text-text-muted">
                        Declutter
                      </div>
                      <label className="flex items-center justify-between gap-3 rounded px-2 py-1.5 text-xs text-text hover:bg-surface-hover">
                        <span>Fade unselected</span>
                        <input
                          type="checkbox"
                          checked={declutterState.fadeUnselected}
                          onChange={(e) =>
                            setFadeUnselected(
                              currentProject.id,
                              e.target.checked,
                            )
                          }
                          className="accent-action"
                        />
                      </label>
                      <label className="flex items-center justify-between gap-3 rounded px-2 py-1.5 text-xs text-text hover:bg-surface-hover">
                        <span>Hide isolates</span>
                        <input
                          type="checkbox"
                          checked={declutterState.hideIsolates}
                          onChange={(e) =>
                            setHideIsolates(currentProject.id, e.target.checked)
                          }
                          className="accent-action"
                        />
                      </label>
                      <label className="flex items-center justify-between gap-3 rounded px-2 py-1.5 text-xs text-text hover:bg-surface-hover">
                        <span>Hide low-degree nodes</span>
                        <input
                          type="checkbox"
                          checked={declutterState.hideLowDegree}
                          onChange={(e) =>
                            setHideLowDegree(
                              currentProject.id,
                              e.target.checked,
                            )
                          }
                          className="accent-action"
                        />
                      </label>
                    </div>
                  </div>
                )}
              </div>

              <div className="relative">
                <button
                  onClick={() => setShowHiddenItems((open) => !open)}
                  className="flex items-center gap-1 px-2 py-1 text-xs text-text-muted hover:text-text hover:bg-surface-hover rounded"
                  title="Show hidden items"
                >
                  <Eye size={12} />
                  Hidden{" "}
                  {manualHiddenNodeIds.size + manualHiddenEdgeIds.size > 0
                    ? `(${manualHiddenNodeIds.size + manualHiddenEdgeIds.size})`
                    : ""}
                </button>
                {showHiddenItems && (
                  <div className="absolute right-0 bottom-11 z-50 w-80 rounded border border-border bg-surface shadow-lg p-2">
                    <div className="flex items-center justify-between mb-2">
                      <span className="text-xs font-medium text-text">
                        Hidden Items
                      </span>
                      <button
                        onClick={() =>
                          currentProject && unhideAll(currentProject.id)
                        }
                        disabled={
                          !currentProject ||
                          (manualHiddenNodeIds.size === 0 &&
                            manualHiddenEdgeIds.size === 0)
                        }
                        className="text-[11px] text-action disabled:opacity-40"
                      >
                        Unhide all
                      </button>
                    </div>
                    {hiddenEntities.length === 0 && hiddenEdges.length === 0 ? (
                      <div className="text-[11px] text-text-muted">
                        No hidden items.
                      </div>
                    ) : (
                      <div className="max-h-72 overflow-auto space-y-2">
                        {hiddenEntities.length > 0 && (
                          <div>
                            <div className="mb-1 text-[10px] uppercase tracking-wide text-text-muted">
                              Entities
                            </div>
                            <div className="space-y-1">
                              {hiddenEntities.map((entity) => (
                                <div
                                  key={entity.id}
                                  className="flex items-center justify-between gap-2 rounded bg-bg px-2 py-1"
                                >
                                  <div className="min-w-0">
                                    <div className="truncate text-xs text-text">
                                      {entity.value}
                                    </div>
                                    <div className="text-[10px] text-text-muted">
                                      {entity.type}
                                    </div>
                                  </div>
                                  <button
                                    onClick={() =>
                                      currentProject &&
                                      unhideNode(currentProject.id, entity.id)
                                    }
                                    className="text-[11px] text-action"
                                  >
                                    Show
                                  </button>
                                </div>
                              ))}
                            </div>
                          </div>
                        )}
                        {hiddenEdges.length > 0 && (
                          <div>
                            <div className="mb-1 text-[10px] uppercase tracking-wide text-text-muted">
                              Edges
                            </div>
                            <div className="space-y-1">
                              {hiddenEdges.map((edge) => (
                                <div
                                  key={edge.id}
                                  className="flex items-center justify-between gap-2 rounded bg-bg px-2 py-1"
                                >
                                  <div className="min-w-0">
                                    <div className="truncate text-xs text-text">
                                      {edge.label || "Edge"}
                                    </div>
                                    <div className="text-[10px] text-text-muted">
                                      {edge.source_id.slice(0, 6)} {"->"}{" "}
                                      {edge.target_id.slice(0, 6)}
                                    </div>
                                  </div>
                                  <button
                                    onClick={() =>
                                      currentProject &&
                                      unhideEdge(currentProject.id, edge.id)
                                    }
                                    className="text-[11px] text-action"
                                  >
                                    Show
                                  </button>
                                </div>
                              ))}
                            </div>
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                )}
              </div>

            </>
        </>
    </div>
  );
}
