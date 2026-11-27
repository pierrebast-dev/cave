import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Building2, GitFork, Maximize, ZoomIn, ZoomOut } from "lucide-react";

import { Button } from "@/components/ui/button";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { buildFamilyTree, formatLifespan, type TreeNodeLayout, type TreeOrientation } from "../../lib/familyTree";
import { useGraphStore } from "../../stores/graphStore";
import { useUIStore } from "../../stores/uiStore";
import { EmptyState } from "../shell/EmptyStates";

const MIN_ZOOM = 0.15;
const MAX_ZOOM = 2.5;
const FIT_PADDING = 48;
const DOCK_SPACE = 72; // keep the bottom dock clear when fitting

interface View {
  x: number;
  y: number;
  k: number;
}

const clampZoom = (k: number) => Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, k));

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "") + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase() || "?";
}

/**
 * Tree (genealogy) view: Person entities linked by parent/spouse/sibling relations, laid
 * out by `lib/familyTree` (generations top → bottom, orthogonal connectors). SVG lines +
 * HTML cards in one transformed layer; drag to pan, wheel / dock to zoom.
 */
export function TreeView() {
  const entities = useGraphStore((s) => s.entities);
  const edges = useGraphStore((s) => s.edges);
  const selectedNodeIds = useGraphStore((s) => s.selectedNodeIds);
  const selectNode = useGraphStore((s) => s.selectNode);
  const loading = useGraphStore((s) => s.loading);

  const [orientation, setOrientation] = useState<TreeOrientation>("TB");
  const layout = useMemo(
    () => buildFamilyTree(entities.values(), edges.values(), { orientation }),
    [entities, edges, orientation],
  );

  const viewportRef = useRef<HTMLDivElement | null>(null);
  const [view, setView] = useState<View>({ x: 0, y: 0, k: 1 });
  const panRef = useRef<{ x: number; y: number; vx: number; vy: number; moved: boolean } | null>(null);
  const [panning, setPanning] = useState(false);

  const fit = useCallback(() => {
    const el = viewportRef.current;
    if (!el || layout.width === 0) return;
    const w = el.clientWidth;
    const h = el.clientHeight - DOCK_SPACE;
    const k = clampZoom(Math.min(1, (w - FIT_PADDING * 2) / layout.width, (h - FIT_PADDING * 2) / layout.height));
    setView({ k, x: (w - layout.width * k) / 2, y: Math.max(FIT_PADDING, (h - layout.height * k) / 2) });
  }, [layout.width, layout.height]);

  // Fit when the structure changes shape (new family, orientation switch).
  const shapeKey = `${orientation}|${layout.nodes.length}|${Math.round(layout.width)}x${Math.round(layout.height)}`;
  useLayoutEffect(() => {
    fit();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shapeKey]);

  const zoomAt = useCallback((factor: number, cx?: number, cy?: number) => {
    const el = viewportRef.current;
    if (!el) return;
    const px = cx ?? el.clientWidth / 2;
    const py = cy ?? el.clientHeight / 2;
    setView((v) => {
      const k = clampZoom(v.k * factor);
      const ratio = k / v.k;
      return { k, x: px - (px - v.x) * ratio, y: py - (py - v.y) * ratio };
    });
  }, []);

  // Wheel needs a non-passive native listener to prevent page scroll.
  useEffect(() => {
    const el = viewportRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = el.getBoundingClientRect();
      const factor = Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0015));
      zoomAt(factor, e.clientX - rect.left, e.clientY - rect.top);
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [zoomAt, layout.nodes.length]);

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    panRef.current = { x: e.clientX, y: e.clientY, vx: view.x, vy: view.y, moved: false };
  };
  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const pan = panRef.current;
    if (!pan) return;
    const dx = e.clientX - pan.x;
    const dy = e.clientY - pan.y;
    if (!pan.moved && Math.hypot(dx, dy) < 4) return;
    if (!pan.moved) {
      pan.moved = true;
      setPanning(true);
      e.currentTarget.setPointerCapture(e.pointerId);
    }
    setView((v) => ({ ...v, x: pan.vx + dx, y: pan.vy + dy }));
  };
  const onPointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    const pan = panRef.current;
    panRef.current = null;
    setPanning(false);
    if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
    // Click on the empty background clears the selection.
    if (pan && !pan.moved && e.target === e.currentTarget) selectNode(null);
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.target !== e.currentTarget) return;
    const step = 48;
    const moves: Record<string, [number, number]> = {
      ArrowLeft: [step, 0],
      ArrowRight: [-step, 0],
      ArrowUp: [0, step],
      ArrowDown: [0, -step],
    };
    if (moves[e.key]) {
      e.preventDefault();
      const [dx, dy] = moves[e.key];
      setView((v) => ({ ...v, x: v.x + dx, y: v.y + dy }));
    }
  };

  const openCard = (id: string, additive: boolean) => {
    if (panRef.current?.moved) return;
    selectNode(id, additive ? "toggle" : "replace");
    const ui = useUIStore.getState();
    if (!ui.rightOpen || ui.rightMode !== "inspector") ui.toggleRight("inspector");
  };

  if (layout.nodes.length === 0) {
    if (loading) return <div className="h-full w-full bg-background" />;
    return (
      <EmptyState
        icon={GitFork}
        title="No family links."
        hint="Link Person entities with parent_of, married_to or sibling_of."
      />
    );
  }

  return (
    <div className="relative h-full w-full overflow-hidden bg-background">
      <div
        ref={viewportRef}
        role="group"
        aria-label="Family tree — drag to pan, scroll to zoom, arrow keys to move"
        tabIndex={0}
        className={`absolute inset-0 touch-none outline-none ${panning ? "cursor-grabbing" : "cursor-grab"}`}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        onKeyDown={onKeyDown}
      >
        <div
          className="pointer-events-none absolute left-0 top-0 origin-top-left"
          style={{
            transform: `translate(${view.x}px, ${view.y}px) scale(${view.k})`,
            width: layout.width,
            height: layout.height,
          }}
        >
          <svg
            width={layout.width}
            height={layout.height}
            className="absolute left-0 top-0 overflow-visible"
            aria-hidden
          >
            {layout.connectors.map((c) => (
              <path
                key={c.id}
                d={c.d}
                fill="none"
                stroke="#48484A"
                strokeWidth={1}
                vectorEffect="non-scaling-stroke"
                strokeDasharray={c.kind === "sibling" ? "3 3" : undefined}
                shapeRendering="crispEdges"
              />
            ))}
          </svg>
          {layout.nodes.map((node) => (
            <PersonCard
              key={node.id}
              node={node}
              selected={selectedNodeIds.has(node.id)}
              onSelect={openCard}
            />
          ))}
        </div>
      </div>

      {layout.issues.length > 0 && (
        <div
          className="surface-float absolute left-3 top-3 z-10 max-w-sm rounded-lg px-3 py-2 text-[12px] text-muted-foreground"
          title={layout.issues.join("\n")}
        >
          {layout.issues.length} inconsistent link{layout.issues.length > 1 ? "s" : ""} ignored
        </div>
      )}

      <TreeDock
        orientation={orientation}
        onOrientation={setOrientation}
        onZoomIn={() => zoomAt(1.25)}
        onZoomOut={() => zoomAt(0.8)}
        onFit={fit}
        zoom={view.k}
      />
    </div>
  );
}

function PersonCard({
  node,
  selected,
  onSelect,
}: {
  node: TreeNodeLayout;
  selected: boolean;
  onSelect: (id: string, additive: boolean) => void;
}) {
  const { person } = node;
  const lifespan = formatLifespan(person.birth, person.death);
  const [imageFailed, setImageFailed] = useState(false);
  const showImage = Boolean(person.imageUrl) && !imageFailed;
  const org = person.orgs[0];

  return (
    <button
      type="button"
      data-entity-id={node.id}
      aria-pressed={selected}
      aria-label={`${person.name}${lifespan ? `, ${lifespan}` : ""}`}
      onPointerDown={(e) => e.stopPropagation()}
      onClick={(e) => onSelect(node.id, e.ctrlKey || e.metaKey || e.shiftKey)}
      className={`pointer-events-auto absolute flex cursor-pointer items-center gap-2.5 rounded-lg border bg-card px-2.5 text-left transition-colors duration-150 hover:bg-elevated focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
        selected ? "border-foreground shadow-[0_0_0_1px_var(--cave-text)]" : "border-border hover:border-[#48484A]"
      }`}
      style={{ left: node.x, top: node.y, width: node.width, height: node.height }}
    >
      <span className="flex size-9 shrink-0 items-center justify-center overflow-hidden rounded-full border border-border bg-elevated text-[11px] font-medium text-muted-foreground">
        {showImage ? (
          <img
            src={person.imageUrl!}
            alt=""
            className="size-full object-cover"
            draggable={false}
            onError={() => setImageFailed(true)}
          />
        ) : (
          initials(person.name)
        )}
      </span>
      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="truncate text-[13px] font-medium leading-tight text-foreground">{person.name}</span>
        {lifespan && <span className="truncate text-[11px] leading-tight text-muted-foreground tabular-nums">{lifespan}</span>}
        {org && (
          <span
            className="flex max-w-full items-center gap-1 truncate text-[10.5px] leading-tight text-muted-foreground"
            title={person.orgs.join(", ")}
          >
            <Building2 className="size-3 shrink-0" />
            <span className="truncate">
              {org}
              {person.orgs.length > 1 ? ` +${person.orgs.length - 1}` : ""}
            </span>
          </span>
        )}
      </span>
    </button>
  );
}

function TreeDock({
  orientation,
  onOrientation,
  onZoomIn,
  onZoomOut,
  onFit,
  zoom,
}: {
  orientation: TreeOrientation;
  onOrientation: (o: TreeOrientation) => void;
  onZoomIn: () => void;
  onZoomOut: () => void;
  onFit: () => void;
  zoom: number;
}) {
  const iconBtn = "size-7 text-muted-foreground hover:text-foreground";
  return (
    <div
      role="toolbar"
      aria-label="Tree tools"
      className="surface-float absolute bottom-4 left-1/2 z-20 flex -translate-x-1/2 items-center gap-0.5 rounded-xl px-1.5 py-1"
    >
      <Tooltip>
        <TooltipTrigger asChild>
          <Button variant="ghost" size="icon-xs" className={iconBtn} onClick={onZoomOut} disabled={zoom <= MIN_ZOOM} aria-label="Zoom out">
            <ZoomOut />
          </Button>
        </TooltipTrigger>
        <TooltipContent side="top">Zoom out</TooltipContent>
      </Tooltip>
      <span className="w-10 text-center text-[11px] text-muted-foreground tabular-nums" aria-live="polite">
        {Math.round(zoom * 100)}%
      </span>
      <Tooltip>
        <TooltipTrigger asChild>
          <Button variant="ghost" size="icon-xs" className={iconBtn} onClick={onZoomIn} disabled={zoom >= MAX_ZOOM} aria-label="Zoom in">
            <ZoomIn />
          </Button>
        </TooltipTrigger>
        <TooltipContent side="top">Zoom in</TooltipContent>
      </Tooltip>
      <Tooltip>
        <TooltipTrigger asChild>
          <Button variant="ghost" size="icon-xs" className={iconBtn} onClick={onFit} aria-label="Fit to view">
            <Maximize />
          </Button>
        </TooltipTrigger>
        <TooltipContent side="top">Fit to view</TooltipContent>
      </Tooltip>
      <div className="mx-1 h-4 w-px bg-border" aria-hidden />
      <ToggleGroup
        type="single"
        value={orientation}
        onValueChange={(v: string) => v && onOrientation(v as TreeOrientation)}
        aria-label="Orientation"
        className="gap-0.5"
      >
        <ToggleGroupItem
          value="TB"
          aria-label="Top to bottom"
          className="h-7 min-w-0 rounded-md px-2 text-[12px] text-muted-foreground aria-checked:bg-elevated aria-checked:text-foreground data-[state=on]:bg-elevated data-[state=on]:text-foreground"
        >
          TB
        </ToggleGroupItem>
        <ToggleGroupItem
          value="LR"
          aria-label="Left to right"
          className="h-7 min-w-0 rounded-md px-2 text-[12px] text-muted-foreground aria-checked:bg-elevated aria-checked:text-foreground data-[state=on]:bg-elevated data-[state=on]:text-foreground"
        >
          LR
        </ToggleGroupItem>
      </ToggleGroup>
    </div>
  );
}
