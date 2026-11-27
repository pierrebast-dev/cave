import { lazy, Suspense, useState, useEffect } from "react";
import {
  Trash2,
  Play,
  Copy,
  Focus,
  Loader2,
  Pencil,
  EyeOff,
  Lock,
  Unlock,
  Link2,
  Palette,
  ImageIcon,
  Layers,
  Network,
  MousePointerClick,
  ChevronDown,
  LogOut,
} from "lucide-react";
import { toast } from "sonner";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useGraphStore } from "../stores/graphStore";
import { useProjectStore } from "../stores/projectStore";
import { useUIStore } from "../stores/uiStore";
import { useClusterStore } from "../stores/clusterStore";
import type { TransformInfo } from "../types/transform";
import { api } from "../api/client";
import { getSigmaRef } from "../stores/sigmaRef";
import { resolveEntityIconName } from "../lib/entityIconRegistry";
import { fitGraphToView } from "../lib/graphCamera";
import { addToCluster, groupSelection, removeFromCluster, selectClusterMembers } from "../lib/clusterActions";
import { clusterIndex } from "../lib/clusters";
import { ENTITY_TYPE_META, EntityType } from "../types/entity";
const ChangeIconDialog = lazy(() =>
  import("./ChangeIconDialog").then((module) => ({ default: module.ChangeIconDialog })),
);
const ChangePersonImageDialog = lazy(() =>
  import("./ChangePersonImageDialog").then((module) => ({
    default: module.ChangePersonImageDialog,
  })),
);

interface MenuState {
  open: boolean;
  x: number;
  y: number;
  type: "node" | "edge" | "stage" | "cluster";
  id: string | null;
}

/**
 * Canvas right-click menu (graph nodes, edges, collapsed clusters, empty stage).
 * Rendered as a shadcn DropdownMenu anchored at the cursor, so it shares the dark
 * popover styling and gets real submenus ("Add to cluster ▸", transforms).
 */
export function ContextMenu() {
  const [menu, setMenu] = useState<MenuState>({ open: false, x: 0, y: 0, type: "stage", id: null });
  const [transforms, setTransforms] = useState<TransformInfo[]>([]);
  const [runningTransform, setRunningTransform] = useState<string | null>(null);
  const [showChangeIcon, setShowChangeIcon] = useState(false);
  const [showChangeImage, setShowChangeImage] = useState(false);

  const {
    entities,
    edges,
    pinnedNodeIds,
    selectedNodeIds,
    removeEdge,
    selectNode,
    hideNode,
    hideEdge,
    hideConnectedEdges,
    pinNode,
    unpinNode,
    connectionDraft,
    startConnectionDraft,
    cancelConnectionDraft,
  } = useGraphStore();
  const { currentProject } = useProjectStore();
  const clusters = useClusterStore((s) => s.clusters);

  const entity = menu.id && menu.type === "node" ? entities.get(menu.id) : null;
  const edge = menu.id && menu.type === "edge" ? edges.get(menu.id) : null;
  const menuCluster = menu.id && menu.type === "cluster" ? clusters.find((c) => c.id === menu.id) : undefined;
  const isPinned = Boolean(menu.id && pinnedNodeIds.has(menu.id));
  const isConnectionSource = Boolean(menu.id && connectionDraft.sourceId === menu.id);
  const isPersonNode = entity?.type === EntityType.Person;
  // Right-clicking a node inside the selection acts on the whole selection.
  const targetIds =
    entity && selectedNodeIds.has(entity.id) && selectedNodeIds.size > 1 ? [...selectedNodeIds] : entity ? [entity.id] : [];
  const entityCluster = entity ? clusterIndex(clusters).get(entity.id) : undefined;

  // Listen for context menu events from GraphCanvas
  useEffect(() => {
    const handler = (e: Event) => {
      const detail = (e as CustomEvent).detail;
      setMenu({ open: true, x: detail.x, y: detail.y, type: detail.type, id: detail.id });
      setRunningTransform(null);
      setTransforms([]);

      // Fetch transforms if right-clicked a node
      if (detail.type === "node" && detail.id) {
        api.transforms
          .forEntity(detail.id)
          .then(setTransforms)
          .catch(() => setTransforms([]));
      }
    };

    window.addEventListener("ogi-context-menu", handler);
    return () => window.removeEventListener("ogi-context-menu", handler);
  }, []);

  const close = () => setMenu((m) => ({ ...m, open: false }));

  // Entities go through the shared confirmation dialog; edges are deleted directly (Ctrl+Z undoes).
  const handleDeleteEntity = () => {
    if (targetIds.length === 0) return;
    useUIStore.getState().requestDelete(targetIds);
  };

  const handleDeleteEdge = async () => {
    if (!currentProject || !menu.id) return;
    try {
      await removeEdge(currentProject.id, menu.id);
      toast.success("Relationship deleted", { description: "Undo with Ctrl+Z." });
    } catch (e) {
      toast.error(`Delete failed: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const handleCopyValue = () => {
    if (entity) {
      void navigator.clipboard.writeText(entity.value);
      toast.success("Copied to clipboard");
    }
  };

  const handleExpandNeighbors = async () => {
    if (!currentProject || !menu.id || menu.type !== "node") return;
    try {
      const before = useGraphStore.getState().entities.size;
      const { entities: neighborEntities, edges: neighborEdges } = await api.graph.neighbors(currentProject.id, menu.id);
      const { addEntity, addEdge } = useGraphStore.getState();
      for (const item of neighborEntities) addEntity(currentProject.id, item);
      for (const item of neighborEdges) addEdge(currentProject.id, item);
      const after = useGraphStore.getState().entities.size;
      toast.success(`Expanded neighbors: +${Math.max(0, after - before)} entities`);
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      toast.error(`Failed to expand neighbors: ${msg}`);
    }
  };

  const handleEditProperties = () => {
    if (!menu.id || menu.type !== "node") return;
    selectNode(menu.id);
    window.dispatchEvent(new CustomEvent("ogi-edit-properties", { detail: { entityId: menu.id } }));
  };

  const handleTogglePin = () => {
    if (!currentProject || !menu.id || menu.type !== "node") return;
    if (isPinned) unpinNode(currentProject.id, menu.id);
    else pinNode(currentProject.id, menu.id);
  };

  const handleStartConnection = () => {
    if (!menu.id || menu.type !== "node") return;
    if (isConnectionSource) {
      cancelConnectionDraft();
      toast.success("Connection mode cancelled");
    } else {
      startConnectionDraft(menu.id);
      selectNode(menu.id);
      toast.success("Connection mode started. Select a target node.");
    }
  };

  const handleSaveIcon = async (iconName: string) => {
    if (!currentProject || !entity) return;
    try {
      const defaultIcon = ENTITY_TYPE_META[entity.type]?.icon ?? iconName;
      const normalizedIcon =
        resolveEntityIconName(iconName) === resolveEntityIconName(defaultIcon) ? defaultIcon : iconName;
      const updated = await api.entities.update(currentProject.id, entity.id, { icon: normalizedIcon });
      const { entities: entityMap } = useGraphStore.getState();
      entityMap.set(updated.id, updated);
      useGraphStore.setState({ entities: new Map(entityMap) });
      toast.success("Node icon updated");
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      toast.error(`Icon update failed: ${msg}`);
      throw e;
    }
  };

  const handleSavePersonImage = async (file: File) => {
    if (!currentProject || !entity || entity.type !== EntityType.Person) return;
    try {
      const result = await api.entities.uploadPersonImage(currentProject.id, entity.id, file);
      const updated = result.entity;
      const { entities: entityMap } = useGraphStore.getState();
      entityMap.set(updated.id, updated);
      useGraphStore.setState({ entities: new Map(entityMap) });
      toast.success("Person image updated");
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      toast.error(`Image update failed: ${msg}`);
      throw e;
    }
  };

  const handleRemovePersonImage = async () => {
    if (!currentProject || !entity || entity.type !== EntityType.Person) return;
    try {
      const updated = await api.entities.update(currentProject.id, entity.id, {
        properties: {
          ...entity.properties,
          visual_image_url: null,
          visual_image_backend: null,
          visual_image_path: null,
          visual_image_content_type: null,
        },
      });
      const { entities: entityMap } = useGraphStore.getState();
      entityMap.set(updated.id, updated);
      useGraphStore.setState({ entities: new Map(entityMap) });
      toast.success("Person image removed");
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      toast.error(`Image update failed: ${msg}`);
      throw e;
    }
  };

  const handleRunTransform = async (name: string) => {
    if (!currentProject || !menu.id) return;
    setRunningTransform(name);
    try {
      const run = await api.transforms.run(name, menu.id, currentProject.id);
      if (run.result) {
        const { addEntity, addEdge } = useGraphStore.getState();
        for (const newEntity of run.result.entities) addEntity(currentProject.id, newEntity);
        for (const newEdge of run.result.edges) addEdge(currentProject.id, newEdge);
        toast.success(`${name}: found ${run.result.entities.length} entities`);
      }
      if (run.error) toast.error(`${name}: ${run.error}`);
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      toast.error(`Transform failed: ${msg}`);
    } finally {
      setRunningTransform(null);
      close();
    }
  };

  const subject = targetIds.length > 1 ? `${targetIds.length} entities` : null;

  return (
    <>
      <DropdownMenu open={menu.open} onOpenChange={(open) => setMenu((m) => ({ ...m, open }))} modal={false}>
        <DropdownMenuTrigger asChild>
          {/* Invisible anchor at the cursor. */}
          <span
            aria-hidden
            className="pointer-events-none fixed size-0"
            style={{ left: menu.x, top: menu.y }}
          />
        </DropdownMenuTrigger>
        <DropdownMenuContent
          align="start"
          side="bottom"
          sideOffset={2}
          collisionPadding={8}
          className="w-60 [&_[role=menuitem]]:py-1 [&_[role=menuitem]]:text-[13px]"
          onCloseAutoFocus={(e) => e.preventDefault()}
        >
          {menu.type === "node" && entity && (
            <>
              <DropdownMenuLabel className="truncate text-xs font-normal text-muted-foreground">
                {subject ?? entity.value}
              </DropdownMenuLabel>
              <DropdownMenuItem onSelect={() => selectNode(entity.id)}>
                <MousePointerClick /> Select
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => void handleExpandNeighbors()}>
                <Network /> Expand neighbors
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={handleEditProperties}>
                <Pencil /> Edit properties…
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={handleCopyValue}>
                <Copy /> Copy value
              </DropdownMenuItem>

              <DropdownMenuSeparator />
              <DropdownMenuItem onSelect={() => groupSelection(targetIds)}>
                <Layers /> {targetIds.length > 1 ? "Group selection…" : "Group into cluster…"}
              </DropdownMenuItem>
              <DropdownMenuSub>
                <DropdownMenuSubTrigger>
                  <Layers /> Add to cluster
                </DropdownMenuSubTrigger>
                <DropdownMenuSubContent className="w-48">
                  {clusters.length === 0 ? (
                    <DropdownMenuItem disabled>No clusters yet</DropdownMenuItem>
                  ) : (
                    clusters.map((cluster) => (
                      <DropdownMenuItem
                        key={cluster.id}
                        disabled={targetIds.every((id) => cluster.entity_ids.includes(id))}
                        onSelect={() => void addToCluster(cluster.id, targetIds)}
                      >
                        <span className="size-2.5 shrink-0 rounded-full" style={{ backgroundColor: cluster.color }} />
                        <span className="truncate">{cluster.name}</span>
                      </DropdownMenuItem>
                    ))
                  )}
                  <DropdownMenuSeparator />
                  <DropdownMenuItem onSelect={() => groupSelection(targetIds)}>New cluster…</DropdownMenuItem>
                </DropdownMenuSubContent>
              </DropdownMenuSub>
              {entityCluster && targetIds.length === 1 && (
                <DropdownMenuItem onSelect={() => void removeFromCluster(entityCluster.id, [entity.id])}>
                  <LogOut /> <span className="truncate">Remove from {entityCluster.name}</span>
                </DropdownMenuItem>
              )}

              <DropdownMenuSeparator />
              <DropdownMenuItem onSelect={handleStartConnection}>
                <Link2 /> {isConnectionSource ? "Cancel connection" : "Start connection"}
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={handleTogglePin}>
                {isPinned ? <Unlock /> : <Lock />} {isPinned ? "Unpin node" : "Pin node"}
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => currentProject && hideNode(currentProject.id, entity.id)}>
                <EyeOff /> Hide node
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => currentProject && hideConnectedEdges(currentProject.id, entity.id)}>
                <EyeOff /> Hide connected edges
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => setShowChangeIcon(true)}>
                <Palette /> Change icon…
              </DropdownMenuItem>
              {isPersonNode && (
                <DropdownMenuItem onSelect={() => setShowChangeImage(true)}>
                  <ImageIcon /> Change image…
                </DropdownMenuItem>
              )}

              {transforms.length > 0 && (
                <DropdownMenuSub>
                  <DropdownMenuSubTrigger>
                    <Play /> Run transform
                  </DropdownMenuSubTrigger>
                  <DropdownMenuSubContent className="max-h-72 w-60 overflow-y-auto">
                    {transforms.map((t) => (
                      <DropdownMenuItem
                        key={t.name}
                        disabled={runningTransform !== null}
                        onSelect={(e) => {
                          e.preventDefault();
                          void handleRunTransform(t.name);
                        }}
                      >
                        {runningTransform === t.name ? <Loader2 className="animate-spin" /> : <Play />}
                        <span className="truncate">{t.display_name}</span>
                      </DropdownMenuItem>
                    ))}
                  </DropdownMenuSubContent>
                </DropdownMenuSub>
              )}

              <DropdownMenuSeparator />
              <DropdownMenuItem variant="destructive" onSelect={handleDeleteEntity}>
                <Trash2 /> {subject ? `Delete ${subject}…` : "Delete entity…"}
              </DropdownMenuItem>
            </>
          )}

          {menu.type === "edge" && (
            <>
              {edge && (
                <DropdownMenuLabel className="truncate text-xs font-normal text-muted-foreground">
                  {edge.label || "Relationship"}
                </DropdownMenuLabel>
              )}
              <DropdownMenuItem onSelect={() => currentProject && menu.id && hideEdge(currentProject.id, menu.id)}>
                <EyeOff /> Hide edge
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem variant="destructive" onSelect={() => void handleDeleteEdge()}>
                <Trash2 /> Delete relationship
              </DropdownMenuItem>
            </>
          )}

          {menu.type === "cluster" && menuCluster && (
            <>
              <DropdownMenuLabel className="flex items-center gap-2 text-xs font-normal text-muted-foreground">
                <span className="size-2.5 shrink-0 rounded-full" style={{ backgroundColor: menuCluster.color }} />
                <span className="truncate">{menuCluster.name}</span>
              </DropdownMenuLabel>
              <DropdownMenuItem onSelect={() => selectClusterMembers(menuCluster.id)}>
                <MousePointerClick /> Select members
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => void useClusterStore.getState().setCollapsed(menuCluster.id, false)}>
                <ChevronDown /> Expand cluster
              </DropdownMenuItem>
              <DropdownMenuItem
                onSelect={() => useClusterStore.getState().openDialog({ kind: "rename", clusterId: menuCluster.id })}
              >
                <Pencil /> Rename…
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem
                variant="destructive"
                onSelect={() => useClusterStore.getState().openDialog({ kind: "delete", clusterId: menuCluster.id })}
              >
                <Trash2 /> Delete cluster…
              </DropdownMenuItem>
            </>
          )}

          {menu.type === "stage" && (
            <>
              <DropdownMenuItem onSelect={() => fitGraphToView(getSigmaRef())}>
                <Focus /> Fit to screen
              </DropdownMenuItem>
              {selectedNodeIds.size > 0 && (
                <DropdownMenuItem onSelect={() => groupSelection()}>
                  <Layers /> Group selection ({selectedNodeIds.size})…
                </DropdownMenuItem>
              )}
            </>
          )}
        </DropdownMenuContent>
      </DropdownMenu>

      <Suspense fallback={null}>
        <ChangeIconDialog
          open={showChangeIcon && Boolean(entity)}
          currentIcon={entity?.icon ?? "hash"}
          entityLabel={entity?.value ?? ""}
          onClose={() => setShowChangeIcon(false)}
          onSave={handleSaveIcon}
        />
      </Suspense>

      <Suspense fallback={null}>
        <ChangePersonImageDialog
          open={showChangeImage && isPersonNode}
          currentImageUrl={
            typeof entity?.properties?.visual_image_url === "string" ? entity.properties.visual_image_url : ""
          }
          projectId={currentProject?.id ?? null}
          entityId={entity?.id ?? null}
          entityLabel={entity?.value ?? ""}
          onClose={() => setShowChangeImage(false)}
          onSave={handleSavePersonImage}
          onRemove={handleRemovePersonImage}
        />
      </Suspense>
    </>
  );
}
