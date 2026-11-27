import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, GanttChart, Loader2, Pause, Play, RotateCcw } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { api } from "../../api/client";
import {
  INTERVAL_MS,
  bucketDomain,
  clampWindow,
  columnize,
  countInWindow,
  createTimeScale,
  formatTick,
  formatWindow,
  isFullWindow,
  moveWindow,
  parseTimestamp,
  resizeWindow,
  stackDots,
  timeTicks,
  type PositionedBucket,
  type TimeDomain,
  type TimeWindow,
  type TimelineInterval,
} from "../../lib/timelineScale";
import { useGraphStore } from "../../stores/graphStore";
import { useProjectStore } from "../../stores/projectStore";
import { EmptyState } from "../shell/EmptyStates";
import { GraphStage } from "./GraphStage";

/** Event types drawn as dots: entity creation + investigation events (STEP4-SPEC §3). */
const DOT_EVENT_TYPES = ["entity_created", "investigation_event"];

const INTERVALS: { id: TimelineInterval; label: string }[] = [
  { id: "minute", label: "Minute" },
  { id: "hour", label: "Hour" },
  { id: "day", label: "Day" },
  { id: "week", label: "Week" },
];

const STRIP_HEIGHT = 200;
const PAD_X = 24;
const AXIS_Y = STRIP_HEIGHT - 44; // axis line, tick labels below
const DOT_R = 3;
const DOT_STEP = 9; // vertical spacing of stacked dots
// Keep the tallest stack (+n label) clear of the dock at the top-right.
const MAX_STACK = Math.min(8, Math.floor((AXIS_Y - 80) / DOT_STEP));
const HANDLE_W = 8;
const PLAY_MS = 900;

type DragMode =
  | { kind: "create"; anchor: number }
  | { kind: "move"; grab: number; start: TimeWindow }
  | { kind: "resize"; edge: "from" | "to" };

function useElementWidth<T extends HTMLElement>() {
  const ref = useRef<T | null>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const update = () => setWidth(el.clientWidth);
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, width] as const;
}

/**
 * Timeline view: a thin time axis with one dot per event (stacked per bucket, "+n" past
 * the stack limit) and a brush. The brushed window filters the graph shown below via
 * `graph/window`; clearing the brush restores the full graph.
 */
export function TimelineView() {
  const projectId = useProjectStore((s) => s.currentProject?.id ?? null);
  const loadGraph = useGraphStore((s) => s.loadGraph);
  const loadGraphWindow = useGraphStore((s) => s.loadGraphWindow);

  const [interval, setIntervalValue] = useState<TimelineInterval>("day");
  const [buckets, setBuckets] = useState<PositionedBucket[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [win, setWin] = useState<TimeWindow | null>(null);
  const [dragging, setDragging] = useState(false);
  const [playing, setPlaying] = useState(false);

  const [containerRef, width] = useElementWidth<HTMLDivElement>();
  const svgRef = useRef<SVGSVGElement | null>(null);
  const dragRef = useRef<DragMode | null>(null);

  // ── data ────────────────────────────────────────────────────────────────
  useEffect(() => {
    if (!projectId) return;
    let cancelled = false;
    api.timeline
      .get(projectId, interval)
      .then((data) => {
        if (cancelled) return;
        setError(null);
        setBuckets(
          data.buckets
            .map((b) => ({
              start: parseTimestamp(b.bucket_start),
              end: parseTimestamp(b.bucket_end),
              count: DOT_EVENT_TYPES.reduce((sum, t) => sum + (b.event_types[t] ?? 0), 0),
            }))
            .filter((b) => b.count > 0 && Number.isFinite(b.start) && Number.isFinite(b.end)),
        );
      })
      .catch((err: Error) => {
        if (cancelled) return;
        setError(err.message);
        setBuckets([]);
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, interval]);

  const domain: TimeDomain | null = useMemo(() => (buckets ? bucketDomain(buckets) : null), [buckets]);
  const minSpan = INTERVAL_MS[interval];

  // Keep the brush inside the domain when data / interval changes.
  const [prevDomain, setPrevDomain] = useState(domain);
  if (prevDomain !== domain) {
    setPrevDomain(domain);
    if (win) setWin(domain ? clampWindow(win.from, win.to, domain, Math.min(minSpan, domain[1] - domain[0])) : null);
  }

  const scale = useMemo(
    () => (domain && width > 0 ? createTimeScale(domain, [PAD_X, Math.max(PAD_X + 1, width - PAD_X)]) : null),
    [domain, width],
  );
  const ticks = useMemo(
    () => (domain && width > 0 ? timeTicks(domain, Math.max(2, Math.floor(width / 110))) : null),
    [domain, width],
  );
  const columns = useMemo(
    () => (scale && buckets ? columnize(buckets, scale, DOT_R * 2 + 3) : []),
    [buckets, scale],
  );

  // ── graph filter (debounced, never mid-drag) ────────────────────────────
  const appliedRef = useRef<string>("");
  useEffect(() => {
    if (!projectId || dragging) return;
    const effective = win && domain && !isFullWindow(win, domain) ? win : null;
    const key = effective ? `${effective.from}|${effective.to}` : "";
    if (key === appliedRef.current) return;
    const timer = window.setTimeout(() => {
      appliedRef.current = key;
      if (effective) {
        void loadGraphWindow(projectId, new Date(effective.from).toISOString(), new Date(effective.to).toISOString());
      } else {
        void loadGraph(projectId);
      }
    }, 200);
    return () => window.clearTimeout(timer);
  }, [win, domain, dragging, projectId, loadGraph, loadGraphWindow]);

  // Leaving the view (or switching investigation) restores the unfiltered graph.
  useEffect(() => {
    return () => {
      if (projectId && appliedRef.current !== "") {
        appliedRef.current = "";
        void useGraphStore.getState().loadGraph(projectId);
      }
    };
  }, [projectId]);

  // ── play: step the window across the domain ─────────────────────────────
  const defaultWindow = useCallback((): TimeWindow | null => {
    if (!domain) return null;
    const span = Math.max(minSpan, (domain[1] - domain[0]) / 10);
    return clampWindow(domain[0], domain[0] + span, domain, 0);
  }, [domain, minSpan]);

  useEffect(() => {
    if (!playing || !domain) return;
    const timer = window.setInterval(() => {
      setWin((current) => {
        const base = current ?? defaultWindow();
        if (!base) return current;
        if (base.to >= domain[1]) {
          setPlaying(false);
          return base;
        }
        return current ? moveWindow(base, base.to - base.from, domain) : base;
      });
    }, PLAY_MS);
    return () => window.clearInterval(timer);
  }, [playing, domain, defaultWindow]);

  const togglePlay = () => {
    if (!domain) return;
    if (!playing && (!win || win.to >= domain[1])) setWin(defaultWindow());
    setPlaying((p) => !p);
  };

  const reset = () => {
    setPlaying(false);
    setWin(null);
  };

  // ── brush pointer interactions ──────────────────────────────────────────
  const timeAt = (clientX: number) => {
    const rect = svgRef.current!.getBoundingClientRect();
    return scale!.toTime(clientX - rect.left);
  };

  const onPointerDown = (e: React.PointerEvent<SVGSVGElement>) => {
    if (!scale || !domain || e.button !== 0) return;
    const role = (e.target as Element).getAttribute("data-brush");
    const t = timeAt(e.clientX);
    if (role === "from" || role === "to") dragRef.current = { kind: "resize", edge: role };
    else if (role === "body" && win) dragRef.current = { kind: "move", grab: t, start: win };
    else {
      dragRef.current = { kind: "create", anchor: t };
      setWin(clampWindow(t, t, domain, 0));
    }
    setPlaying(false);
    setDragging(true);
    e.currentTarget.setPointerCapture(e.pointerId);
    e.currentTarget.focus();
  };

  const onPointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const drag = dragRef.current;
    if (!drag || !scale || !domain) return;
    const t = timeAt(e.clientX);
    if (drag.kind === "create") setWin(clampWindow(drag.anchor, t, domain, 0));
    else if (drag.kind === "move") setWin(moveWindow(drag.start, t - drag.grab, domain));
    else setWin((w) => (w ? resizeWindow(w, drag.edge, t, domain, 0) : w));
  };

  const onPointerUp = (e: React.PointerEvent<SVGSVGElement>) => {
    const drag = dragRef.current;
    dragRef.current = null;
    setDragging(false);
    if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
    if (!drag || !domain) return;
    // A plain click (no drag) clears the brush; tiny drags grow to one interval.
    setWin((w) => {
      if (!w) return w;
      if (drag.kind === "create" && scale && Math.abs(scale.toX(w.to) - scale.toX(w.from)) < 3) return null;
      return clampWindow(w.from, w.to, domain, Math.min(minSpan, domain[1] - domain[0]));
    });
  };

  const onKeyDown = (e: React.KeyboardEvent<SVGSVGElement>) => {
    if (!domain) return;
    if (e.key === "Escape") {
      if (win) {
        e.preventDefault();
        reset();
      }
      return;
    }
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    setPlaying(false);
    const dir = e.key === "ArrowLeft" ? -1 : 1;
    const step = Math.max(minSpan, (domain[1] - domain[0]) / 50);
    const base = win ?? defaultWindow();
    if (!base) return;
    if (!win) setWin(base);
    else if (e.shiftKey) setWin(resizeWindow(base, "to", base.to + dir * step, domain, minSpan));
    else setWin(moveWindow(base, dir * step, domain));
  };

  // ── render ──────────────────────────────────────────────────────────────
  if (!projectId) {
    return <EmptyState icon={GanttChart} title="No investigation open." />;
  }

  const loading = buckets === null;
  const total = buckets ? countInWindow(buckets, null) : 0;
  const empty = !loading && total === 0;
  const inWindow = buckets && win ? countInWindow(buckets, win) : total;

  const brush =
    scale && win
      ? { x0: scale.toX(win.from), x1: Math.max(scale.toX(win.to), scale.toX(win.from) + 1) }
      : null;

  return (
    <div className="flex h-full flex-col">
      <div
        ref={containerRef}
        className="relative shrink-0 border-b border-border bg-background"
        style={{ height: STRIP_HEIGHT }}
      >
        {/* Header line: what is shown */}
        <div className="pointer-events-none absolute left-4 top-3 z-10 flex items-baseline gap-2 text-[12px]">
          <span className="font-medium text-foreground">Timeline</span>
          {!loading && !empty && (
            <span className="text-muted-foreground tabular-nums">
              {win ? `${formatWindow(win)} · ${inWindow} of ${total} events` : `${total} events`}
            </span>
          )}
        </div>

        <TimelineDock
          interval={interval}
          onInterval={(v) => {
            setPlaying(false);
            setIntervalValue(v);
          }}
          playing={playing}
          canPlay={Boolean(domain)}
          onPlay={togglePlay}
          onReset={reset}
          canReset={Boolean(win)}
        />

        {loading && (
          <div className="flex h-full items-center justify-center text-[13px] text-muted-foreground">
            <Loader2 className="mr-2 size-4 animate-spin" /> Loading timeline…
          </div>
        )}

        {empty && (
          <EmptyState
            icon={GanttChart}
            title={error ? "Timeline unavailable." : "No events yet."}
            hint={error ?? "Entities and investigation events appear here as they are added."}
          />
        )}

        {!loading && !empty && scale && ticks && (
          <svg
            ref={svgRef}
            width={width}
            height={STRIP_HEIGHT}
            role="slider"
            tabIndex={0}
            aria-label="Time window"
            aria-valuemin={domain![0]}
            aria-valuemax={domain![1]}
            aria-valuenow={win?.from ?? domain![0]}
            aria-valuetext={win ? formatWindow(win) : "No window — full investigation"}
            aria-keyshortcuts="ArrowLeft ArrowRight Shift+ArrowLeft Shift+ArrowRight Escape"
            className="block cursor-crosshair touch-none select-none outline-none focus-visible:ring-1 focus-visible:ring-ring focus-visible:ring-inset"
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={onPointerUp}
            onKeyDown={onKeyDown}
          >
            {/* Axis */}
            <line
              x1={PAD_X}
              x2={width - PAD_X}
              y1={AXIS_Y + 0.5}
              y2={AXIS_Y + 0.5}
              stroke="var(--cave-border)"
              strokeWidth={1}
            />
            {ticks.ticks.map((t) => {
              const x = Math.round(scale.toX(t)) + 0.5;
              return (
                <g key={t} className="pointer-events-none">
                  <line x1={x} x2={x} y1={AXIS_Y} y2={AXIS_Y + 5} stroke="var(--cave-border)" />
                  <text
                    x={x}
                    y={AXIS_Y + 20}
                    textAnchor="middle"
                    className="fill-muted-foreground text-[11px] tabular-nums"
                  >
                    {formatTick(t, ticks.step)}
                  </text>
                </g>
              );
            })}

            {/* Event dots, stacked upward from the axis */}
            {columns.map((col) => {
              const { dots, overflow } = stackDots(col.count, MAX_STACK);
              const active = !win || (col.end > win.from && col.start < win.to);
              const fill = active ? "var(--cave-text)" : "var(--cave-text-secondary)";
              return (
                <g key={`${col.start}-${col.x}`} className="pointer-events-none" opacity={active ? 1 : 0.45}>
                  <title>{`${col.count} event${col.count > 1 ? "s" : ""} · ${formatWindow({ from: col.start, to: col.end })}`}</title>
                  {Array.from({ length: dots }, (_, i) => (
                    <circle key={i} cx={col.x} cy={AXIS_Y - 8 - i * DOT_STEP} r={DOT_R} fill={fill} />
                  ))}
                  {overflow > 0 && (
                    <text
                      x={col.x}
                      y={AXIS_Y - 8 - dots * DOT_STEP - 2}
                      textAnchor="middle"
                      className="fill-muted-foreground text-[10px] tabular-nums"
                    >
                      +{overflow}
                    </text>
                  )}
                </g>
              );
            })}

            {/* Brush */}
            {brush && (
              <g>
                <rect
                  data-brush="body"
                  x={brush.x0}
                  y={40}
                  width={brush.x1 - brush.x0}
                  height={AXIS_Y - 40}
                  fill="var(--cave-text)"
                  fillOpacity={0.06}
                  stroke="var(--cave-text)"
                  strokeOpacity={0.5}
                  strokeWidth={1}
                  className="cursor-grab active:cursor-grabbing"
                />
                {(["from", "to"] as const).map((edge) => {
                  const x = edge === "from" ? brush.x0 : brush.x1;
                  return (
                    <g key={edge}>
                      <rect
                        x={x - 1.5}
                        y={AXIS_Y / 2 + 4}
                        width={3}
                        height={24}
                        rx={1.5}
                        fill="var(--cave-text)"
                        className="pointer-events-none"
                      />
                      <rect
                        data-brush={edge}
                        x={x - HANDLE_W / 2}
                        y={40}
                        width={HANDLE_W}
                        height={AXIS_Y - 40}
                        fill="transparent"
                        className="cursor-ew-resize"
                      />
                    </g>
                  );
                })}
              </g>
            )}
          </svg>
        )}
      </div>

      <div className="min-h-0 flex-1">
        <GraphStage emptyState={!win} />
      </div>
    </div>
  );
}

function TimelineDock({
  interval,
  onInterval,
  playing,
  canPlay,
  onPlay,
  onReset,
  canReset,
}: {
  interval: TimelineInterval;
  onInterval: (v: TimelineInterval) => void;
  playing: boolean;
  canPlay: boolean;
  onPlay: () => void;
  onReset: () => void;
  canReset: boolean;
}) {
  const current = INTERVALS.find((i) => i.id === interval)!;
  return (
    <div
      role="toolbar"
      aria-label="Timeline tools"
      className="surface-float absolute right-3 top-2 z-20 flex items-center gap-0.5 rounded-xl px-1.5 py-1"
    >
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant="ghost"
            size="xs"
            aria-label={`Interval: ${current.label}`}
            className="h-7 gap-1 px-2 text-[12px] text-muted-foreground hover:text-foreground"
          >
            {current.label}
            <ChevronDown className="size-3" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="min-w-[7rem]">
          <DropdownMenuRadioGroup value={interval} onValueChange={(v) => onInterval(v as TimelineInterval)}>
            {INTERVALS.map((i) => (
              <DropdownMenuRadioItem key={i.id} value={i.id} className="text-[13px]">
                {i.label}
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
        </DropdownMenuContent>
      </DropdownMenu>
      <div className="mx-0.5 h-4 w-px bg-border" aria-hidden />
      <Tooltip>
        <TooltipTrigger asChild>
          <Button
            variant="ghost"
            size="icon-xs"
            className="size-7 text-muted-foreground hover:text-foreground"
            onClick={onPlay}
            disabled={!canPlay}
            aria-label={playing ? "Pause" : "Play"}
          >
            {playing ? <Pause /> : <Play />}
          </Button>
        </TooltipTrigger>
        <TooltipContent side="bottom">{playing ? "Pause" : "Play through time"}</TooltipContent>
      </Tooltip>
      <Tooltip>
        <TooltipTrigger asChild>
          <Button
            variant="ghost"
            size="icon-xs"
            className="size-7 text-muted-foreground hover:text-foreground"
            onClick={onReset}
            disabled={!canReset}
            aria-label="Reset window"
          >
            <RotateCcw />
          </Button>
        </TooltipTrigger>
        <TooltipContent side="bottom">Reset (Esc)</TooltipContent>
      </Tooltip>
    </div>
  );
}
