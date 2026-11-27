import { describe, expect, it } from "vitest";

import {
  DAY,
  HOUR,
  MINUTE,
  bucketDomain,
  clampWindow,
  columnize,
  countInWindow,
  createTimeScale,
  hitBucket,
  isFullWindow,
  moveWindow,
  parseTimestamp,
  pickTickStep,
  resizeWindow,
  stackDots,
  timeTicks,
  type TimeDomain,
} from "./timelineScale";

const T0 = Date.UTC(2026, 0, 10, 0, 0, 0);
const domain: TimeDomain = [T0, T0 + 10 * DAY];

describe("parseTimestamp", () => {
  it("reads naive backend timestamps as UTC", () => {
    expect(parseTimestamp("2026-01-10T00:00:00")).toBe(T0);
    expect(parseTimestamp("2026-01-10T00:00:00.123")).toBe(T0 + 123);
  });

  it("respects explicit zones", () => {
    expect(parseTimestamp("2026-01-10T00:00:00Z")).toBe(T0);
    expect(parseTimestamp("2026-01-10T01:00:00+01:00")).toBe(T0);
  });
});

describe("createTimeScale", () => {
  it("maps linearly both ways", () => {
    const s = createTimeScale(domain, [0, 1000]);
    expect(s.toX(T0)).toBe(0);
    expect(s.toX(T0 + 5 * DAY)).toBe(500);
    expect(s.toX(T0 + 10 * DAY)).toBe(1000);
    expect(s.toTime(250)).toBe(T0 + 2.5 * DAY);
    expect(s.toTime(s.toX(T0 + 3 * HOUR))).toBeCloseTo(T0 + 3 * HOUR, 3);
  });

  it("handles a zero-width domain and range", () => {
    expect(createTimeScale([T0, T0], [0, 100]).toX(T0 + 1)).toBe(50);
    expect(createTimeScale(domain, [10, 10]).toTime(10)).toBe(T0);
  });
});

describe("bucketDomain", () => {
  it("returns null with no buckets", () => {
    expect(bucketDomain([])).toBeNull();
  });

  it("covers every bucket with padding", () => {
    const d = bucketDomain([
      { start: T0 + DAY, end: T0 + 2 * DAY },
      { start: T0, end: T0 + DAY },
    ])!;
    expect(d[0]).toBeLessThan(T0);
    expect(d[1]).toBeGreaterThan(T0 + 2 * DAY);
  });

  it("pads a single short bucket to a visible span", () => {
    const d = bucketDomain([{ start: T0, end: T0 }])!;
    expect(d[1] - d[0]).toBeGreaterThan(0);
  });
});

describe("ticks", () => {
  it("picks the smallest step under the tick budget", () => {
    expect(pickTickStep(10 * MINUTE, 12)).toMatchObject({ unit: "minute", count: 1 });
    expect(pickTickStep(10 * DAY, 12)).toMatchObject({ unit: "day", count: 1 });
    expect(pickTickStep(30 * DAY, 8)).toMatchObject({ unit: "day", count: 7 });
    expect(pickTickStep(1000 * 365 * DAY, 5).unit).toBe("year");
  });

  it("returns ascending ticks inside the domain, within the budget", () => {
    for (const span of [30 * MINUTE, 6 * HOUR, 3 * DAY, 60 * DAY, 3 * 365 * DAY]) {
      const d: TimeDomain = [T0 + 7 * MINUTE, T0 + 7 * MINUTE + span];
      const { ticks } = timeTicks(d, 8);
      expect(ticks.length).toBeGreaterThan(0);
      expect(ticks.length).toBeLessThanOrEqual(9);
      for (let i = 0; i < ticks.length; i++) {
        expect(ticks[i]).toBeGreaterThanOrEqual(d[0]);
        expect(ticks[i]).toBeLessThanOrEqual(d[1]);
        if (i > 0) expect(ticks[i]).toBeGreaterThan(ticks[i - 1]);
      }
    }
  });

  it("aligns hour ticks on round local hours", () => {
    const { ticks } = timeTicks([T0 + 17 * MINUTE, T0 + 10 * HOUR], 12);
    for (const t of ticks) {
      const d = new Date(t);
      expect(d.getMinutes()).toBe(0);
      expect(d.getSeconds()).toBe(0);
    }
  });
});

describe("clampWindow", () => {
  it("orders the ends", () => {
    expect(clampWindow(T0 + 3 * DAY, T0 + DAY, domain)).toEqual({ from: T0 + DAY, to: T0 + 3 * DAY });
  });

  it("clamps into the domain", () => {
    expect(clampWindow(T0 - DAY, T0 + 20 * DAY, domain)).toEqual({ from: T0, to: T0 + 10 * DAY });
  });

  it("enforces a minimum span, staying inside the domain", () => {
    const mid = clampWindow(T0 + 5 * DAY, T0 + 5 * DAY, domain, HOUR);
    expect(mid.to - mid.from).toBe(HOUR);
    const edge = clampWindow(T0, T0, domain, HOUR);
    expect(edge).toEqual({ from: T0, to: T0 + HOUR });
    const end = clampWindow(domain[1], domain[1], domain, HOUR);
    expect(end).toEqual({ from: domain[1] - HOUR, to: domain[1] });
  });

  it("caps the minimum span at the domain width", () => {
    const w = clampWindow(T0, T0, [T0, T0 + MINUTE], HOUR);
    expect(w).toEqual({ from: T0, to: T0 + MINUTE });
  });
});

describe("moveWindow", () => {
  const win = { from: T0 + 2 * DAY, to: T0 + 4 * DAY };

  it("shifts keeping the width", () => {
    expect(moveWindow(win, DAY, domain)).toEqual({ from: T0 + 3 * DAY, to: T0 + 5 * DAY });
  });

  it("stops at both domain edges", () => {
    expect(moveWindow(win, -10 * DAY, domain)).toEqual({ from: T0, to: T0 + 2 * DAY });
    expect(moveWindow(win, 50 * DAY, domain)).toEqual({ from: T0 + 8 * DAY, to: T0 + 10 * DAY });
  });

  it("shrinks a window wider than the domain", () => {
    expect(moveWindow({ from: T0 - DAY, to: T0 + 20 * DAY }, 0, domain)).toEqual({ from: T0, to: T0 + 10 * DAY });
  });
});

describe("resizeWindow", () => {
  const win = { from: T0 + 2 * DAY, to: T0 + 4 * DAY };

  it("moves one edge", () => {
    expect(resizeWindow(win, "to", T0 + 6 * DAY, domain)).toEqual({ from: T0 + 2 * DAY, to: T0 + 6 * DAY });
    expect(resizeWindow(win, "from", T0 + DAY, domain)).toEqual({ from: T0 + DAY, to: T0 + 4 * DAY });
  });

  it("swaps edges when crossing", () => {
    expect(resizeWindow(win, "from", T0 + 5 * DAY, domain)).toEqual({ from: T0 + 4 * DAY, to: T0 + 5 * DAY });
  });

  it("clamps and keeps the minimum span", () => {
    expect(resizeWindow(win, "to", T0 + 99 * DAY, domain).to).toBe(domain[1]);
    const tiny = resizeWindow(win, "to", T0 + 2 * DAY, domain, HOUR);
    expect(tiny.to - tiny.from).toBe(HOUR);
  });
});

describe("isFullWindow", () => {
  it("detects a window covering the domain", () => {
    expect(isFullWindow({ from: domain[0], to: domain[1] }, domain)).toBe(true);
    expect(isFullWindow({ from: domain[0] + DAY, to: domain[1] }, domain)).toBe(false);
  });
});

describe("buckets", () => {
  const buckets = [
    { start: T0, end: T0 + DAY, count: 3 },
    { start: T0 + DAY, end: T0 + 2 * DAY, count: 5 },
    { start: T0 + 5 * DAY, end: T0 + 6 * DAY, count: 1 },
  ];

  it("counts everything without a window", () => {
    expect(countInWindow(buckets, null)).toBe(9);
  });

  it("counts buckets whose centre is in the window", () => {
    expect(countInWindow(buckets, { from: T0, to: T0 + 2 * DAY })).toBe(8);
    expect(countInWindow(buckets, { from: T0 + DAY, to: T0 + 2 * DAY })).toBe(5);
    expect(countInWindow(buckets, { from: T0 + 7 * DAY, to: T0 + 8 * DAY })).toBe(0);
  });

  it("hit-tests the nearest dot column within a radius", () => {
    const s = createTimeScale(domain, [0, 1000]);
    expect(hitBucket(buckets, s, s.toX(T0 + 1.5 * DAY) + 3, 6)).toBe(1);
    expect(hitBucket(buckets, s, 400, 6)).toBe(-1);
  });

  it("stacks dots with an overflow count", () => {
    expect(stackDots(3, 5)).toEqual({ dots: 3, overflow: 0 });
    expect(stackDots(12, 5)).toEqual({ dots: 5, overflow: 7 });
    expect(stackDots(0, 5)).toEqual({ dots: 0, overflow: 0 });
    expect(stackDots(-2, 5)).toEqual({ dots: 0, overflow: 0 });
  });
});

describe("columnize", () => {
  const s = createTimeScale(domain, [0, 1000]);

  it("keeps distant buckets apart and drops empty ones", () => {
    const cols = columnize(
      [
        { start: T0 + 5 * DAY, end: T0 + 6 * DAY, count: 2 },
        { start: T0, end: T0 + DAY, count: 1 },
        { start: T0 + 8 * DAY, end: T0 + 9 * DAY, count: 0 },
      ],
      s,
      8,
    );
    expect(cols.map((c) => c.count)).toEqual([1, 2]);
    expect(cols[0].x).toBe(50);
  });

  it("merges buckets closer than the gap, summing counts", () => {
    const cols = columnize(
      [
        { start: T0, end: T0 + MINUTE, count: 1 },
        { start: T0 + MINUTE, end: T0 + 2 * MINUTE, count: 3 },
        { start: T0 + 5 * DAY, end: T0 + 5 * DAY + MINUTE, count: 1 },
      ],
      s,
      8,
    );
    expect(cols).toHaveLength(2);
    expect(cols[0].count).toBe(4);
    expect(cols[0].start).toBe(T0);
    expect(cols[0].end).toBe(T0 + 2 * MINUTE);
  });
});
