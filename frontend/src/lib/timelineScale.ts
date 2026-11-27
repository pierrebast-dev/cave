/**
 * Pure math for the timeline strip: time scale, axis ticks, brush window
 * clamping/moving/resizing, bucket hit-testing. No DOM, no React — unit-tested.
 * Times are epoch milliseconds throughout.
 */

export type TimeDomain = readonly [number, number];

/** A brushed time window [from, to] (ms), always from <= to. */
export interface TimeWindow {
  from: number;
  to: number;
}

export interface TimeScale {
  domain: TimeDomain;
  range: readonly [number, number];
  toX: (t: number) => number;
  toTime: (x: number) => number;
}

export const MINUTE = 60_000;
export const HOUR = 60 * MINUTE;
export const DAY = 24 * HOUR;
export const WEEK = 7 * DAY;

export type TimelineInterval = "minute" | "hour" | "day" | "week";

export const INTERVAL_MS: Record<TimelineInterval, number> = {
  minute: MINUTE,
  hour: HOUR,
  day: DAY,
  week: WEEK,
};

/**
 * Parse a backend timestamp. The API serialises naive datetimes (no offset) that are UTC,
 * so a string without a zone designator is read as UTC rather than local time.
 */
export function parseTimestamp(iso: string): number {
  const hasZone = /(?:[zZ]|[+-]\d{2}:?\d{2})$/.test(iso);
  const normalised = !hasZone && /T\d{2}:\d{2}/.test(iso) ? `${iso}Z` : iso;
  return new Date(normalised).getTime();
}

/** Linear time → pixel scale. A zero-width domain maps everything to the range centre. */
export function createTimeScale(domain: TimeDomain, range: readonly [number, number]): TimeScale {
  const [d0, d1] = domain;
  const [r0, r1] = range;
  const span = d1 - d0;
  const width = r1 - r0;
  return {
    domain,
    range,
    toX: (t) => (span === 0 ? (r0 + r1) / 2 : r0 + ((t - d0) / span) * width),
    toTime: (x) => (width === 0 ? d0 : d0 + ((x - r0) / width) * span),
  };
}

/**
 * Domain covering every bucket, padded a little on both sides so edge dots are not
 * glued to the strip border. Returns null when there is nothing to show.
 */
export function bucketDomain(
  buckets: ReadonlyArray<{ start: number; end: number }>,
  padRatio = 0.02,
): TimeDomain | null {
  if (buckets.length === 0) return null;
  let min = Infinity;
  let max = -Infinity;
  for (const b of buckets) {
    if (b.start < min) min = b.start;
    if (b.end > max) max = b.end;
  }
  if (!Number.isFinite(min) || !Number.isFinite(max)) return null;
  const span = Math.max(max - min, MINUTE);
  const pad = span * padRatio;
  return [min - pad, max + pad];
}

// --- ticks -----------------------------------------------------------------

export type TickUnit = "minute" | "hour" | "day" | "month" | "year";

export interface TickStep {
  unit: TickUnit;
  /** Multiple of the unit (e.g. 6 hours). */
  count: number;
  /** Approximate length in ms (exact for minute/hour/day). */
  ms: number;
}

const TICK_STEPS: TickStep[] = [
  { unit: "minute", count: 1, ms: MINUTE },
  { unit: "minute", count: 5, ms: 5 * MINUTE },
  { unit: "minute", count: 15, ms: 15 * MINUTE },
  { unit: "minute", count: 30, ms: 30 * MINUTE },
  { unit: "hour", count: 1, ms: HOUR },
  { unit: "hour", count: 3, ms: 3 * HOUR },
  { unit: "hour", count: 6, ms: 6 * HOUR },
  { unit: "hour", count: 12, ms: 12 * HOUR },
  { unit: "day", count: 1, ms: DAY },
  { unit: "day", count: 2, ms: 2 * DAY },
  { unit: "day", count: 7, ms: WEEK },
  { unit: "day", count: 14, ms: 2 * WEEK },
  { unit: "month", count: 1, ms: 30 * DAY },
  { unit: "month", count: 3, ms: 91 * DAY },
  { unit: "month", count: 6, ms: 182 * DAY },
  { unit: "year", count: 1, ms: 365 * DAY },
  { unit: "year", count: 5, ms: 5 * 365 * DAY },
  { unit: "year", count: 10, ms: 10 * 365 * DAY },
];

/** Smallest "nice" step that keeps the tick count at or under maxTicks. */
export function pickTickStep(spanMs: number, maxTicks: number): TickStep {
  const limit = Math.max(1, maxTicks);
  return TICK_STEPS.find((step) => spanMs / step.ms <= limit) ?? TICK_STEPS[TICK_STEPS.length - 1];
}

/** Floor a time to the start of its step, in local time (ticks read naturally for the user). */
function floorToStep(t: number, step: TickStep): Date {
  const d = new Date(t);
  d.setSeconds(0, 0);
  switch (step.unit) {
    case "minute":
      d.setMinutes(Math.floor(d.getMinutes() / step.count) * step.count);
      break;
    case "hour":
      d.setMinutes(0);
      d.setHours(Math.floor(d.getHours() / step.count) * step.count);
      break;
    case "day":
      d.setHours(0, 0);
      if (step.count === 7 || step.count === 14) {
        // Weeks start on Monday.
        const offset = (d.getDay() + 6) % 7;
        d.setDate(d.getDate() - offset);
      }
      break;
    case "month":
      d.setHours(0, 0);
      d.setDate(1);
      d.setMonth(Math.floor(d.getMonth() / step.count) * step.count);
      break;
    case "year":
      d.setHours(0, 0);
      d.setMonth(0, 1);
      d.setFullYear(Math.floor(d.getFullYear() / step.count) * step.count);
      break;
  }
  return d;
}

function addStep(d: Date, step: TickStep): Date {
  const next = new Date(d.getTime());
  switch (step.unit) {
    case "minute":
      next.setMinutes(next.getMinutes() + step.count);
      break;
    case "hour":
      next.setHours(next.getHours() + step.count);
      break;
    case "day":
      next.setDate(next.getDate() + step.count);
      break;
    case "month":
      next.setMonth(next.getMonth() + step.count);
      break;
    case "year":
      next.setFullYear(next.getFullYear() + step.count);
      break;
  }
  return next;
}

/** Tick times inside the domain, aligned to a nice local-time step. */
export function timeTicks(domain: TimeDomain, maxTicks: number): { step: TickStep; ticks: number[] } {
  const [d0, d1] = domain;
  const step = pickTickStep(Math.max(d1 - d0, 1), maxTicks);
  const ticks: number[] = [];
  let cursor = floorToStep(d0, step);
  // Hard cap guards against pathological inputs (DST quirks, huge spans).
  for (let i = 0; i < 1000 && cursor.getTime() <= d1; i += 1) {
    if (cursor.getTime() >= d0) ticks.push(cursor.getTime());
    cursor = addStep(cursor, step);
  }
  return { step, ticks };
}

const fmtCache = new Map<string, Intl.DateTimeFormat>();
function fmt(options: Intl.DateTimeFormatOptions): Intl.DateTimeFormat {
  const key = JSON.stringify(options);
  let f = fmtCache.get(key);
  if (!f) {
    f = new Intl.DateTimeFormat(undefined, options);
    fmtCache.set(key, f);
  }
  return f;
}

/** Short axis label for a tick, granularity driven by the step. */
export function formatTick(t: number, step: TickStep): string {
  const d = new Date(t);
  if (step.unit === "minute" || step.unit === "hour") {
    const midnight = d.getHours() === 0 && d.getMinutes() === 0;
    return midnight
      ? fmt({ month: "short", day: "numeric" }).format(d)
      : fmt({ hour: "2-digit", minute: "2-digit" }).format(d);
  }
  if (step.unit === "day") return fmt({ month: "short", day: "numeric" }).format(d);
  if (step.unit === "month") return fmt({ month: "short", year: "numeric" }).format(d);
  return String(d.getFullYear());
}

/** Human label for a window, precision chosen from its length. */
export function formatWindow(win: TimeWindow): string {
  const span = win.to - win.from;
  const opts: Intl.DateTimeFormatOptions =
    span < 2 * DAY
      ? { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }
      : { month: "short", day: "numeric", year: "numeric" };
  const f = fmt(opts);
  return `${f.format(new Date(win.from))} – ${f.format(new Date(win.to))}`;
}

// --- brush -----------------------------------------------------------------

/** Order the ends, clamp into the domain and enforce a minimum width (ms). */
export function clampWindow(from: number, to: number, domain: TimeDomain, minSpan = 0): TimeWindow {
  const [d0, d1] = domain;
  let a = Math.min(from, to);
  let b = Math.max(from, to);
  a = Math.max(d0, Math.min(a, d1));
  b = Math.max(d0, Math.min(b, d1));
  const need = Math.min(minSpan, d1 - d0);
  if (b - a < need) {
    // Grow around the centre, then push back inside the domain.
    const mid = (a + b) / 2;
    a = mid - need / 2;
    b = mid + need / 2;
    if (a < d0) {
      b += d0 - a;
      a = d0;
    }
    if (b > d1) {
      a -= b - d1;
      b = d1;
    }
  }
  return { from: a, to: b };
}

/** Shift a window by delta (ms) keeping its width; stops at the domain edges. */
export function moveWindow(win: TimeWindow, delta: number, domain: TimeDomain): TimeWindow {
  const [d0, d1] = domain;
  const width = Math.min(win.to - win.from, d1 - d0);
  let from = win.from + delta;
  from = Math.max(d0, Math.min(from, d1 - width));
  return { from, to: from + width };
}

/** Drag one edge of the window to time t. Crossing the other edge swaps them. */
export function resizeWindow(
  win: TimeWindow,
  edge: "from" | "to",
  t: number,
  domain: TimeDomain,
  minSpan = 0,
): TimeWindow {
  const anchor = edge === "from" ? win.to : win.from;
  return clampWindow(t, anchor, domain, minSpan);
}

/** True when the window covers (almost) the full domain — i.e. effectively no filter. */
export function isFullWindow(win: TimeWindow, domain: TimeDomain, tolerance = 0.001): boolean {
  const span = domain[1] - domain[0];
  return win.from - domain[0] <= span * tolerance && domain[1] - win.to <= span * tolerance;
}

// --- buckets ---------------------------------------------------------------

export interface PositionedBucket {
  start: number;
  end: number;
  count: number;
}

/** Bucket centre time. */
export function bucketCenter(b: { start: number; end: number }): number {
  return (b.start + b.end) / 2;
}

/** Sum of counts for buckets whose centre falls inside the window. */
export function countInWindow(buckets: ReadonlyArray<PositionedBucket>, win: TimeWindow | null): number {
  let total = 0;
  for (const b of buckets) {
    if (!win) total += b.count;
    else {
      const c = bucketCenter(b);
      if (c >= win.from && c <= win.to) total += b.count;
    }
  }
  return total;
}

/**
 * Index of the bucket whose dot column is nearest to pixel x, within `radius` px.
 * Returns -1 when nothing is close enough.
 */
export function hitBucket(
  buckets: ReadonlyArray<{ start: number; end: number }>,
  scale: Pick<TimeScale, "toX">,
  x: number,
  radius: number,
): number {
  let best = -1;
  let bestDist = Infinity;
  buckets.forEach((b, i) => {
    const dist = Math.abs(scale.toX(bucketCenter(b)) - x);
    if (dist <= radius && dist < bestDist) {
      best = i;
      bestDist = dist;
    }
  });
  return best;
}

/** How many dots to stack for a count, and the overflow shown as "+n". */
export function stackDots(count: number, maxStack: number): { dots: number; overflow: number } {
  const dots = Math.max(0, Math.min(count, maxStack));
  return { dots, overflow: Math.max(0, count - dots) };
}

/** One drawable dot column: buckets merged when their dots would collide. */
export interface DotColumn {
  /** Pixel x of the column (count-weighted mean of the merged buckets). */
  x: number;
  start: number;
  end: number;
  count: number;
}

/**
 * Merge buckets whose dot columns are closer than `minGap` px so stacks never overlap
 * (e.g. minute buckets over a month-long axis). Input order does not matter.
 */
export function columnize(
  buckets: ReadonlyArray<PositionedBucket>,
  scale: Pick<TimeScale, "toX">,
  minGap: number,
): DotColumn[] {
  const sorted = [...buckets].filter((b) => b.count > 0).sort((a, b) => a.start - b.start);
  const columns: DotColumn[] = [];
  for (const b of sorted) {
    const x = scale.toX(bucketCenter(b));
    const last = columns[columns.length - 1];
    if (last && x - last.x < minGap) {
      const count = last.count + b.count;
      last.x = (last.x * last.count + x * b.count) / count;
      last.count = count;
      last.end = Math.max(last.end, b.end);
    } else {
      columns.push({ x, start: b.start, end: b.end, count: b.count });
    }
  }
  return columns;
}
