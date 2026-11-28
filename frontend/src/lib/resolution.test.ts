import { describe, expect, it } from "vitest";

import { formatScore, pairKey, snippetParts, strongPairKeys } from "./resolution";
import type { Match } from "../types/resolution";

function match(a: string, b: string, strong: boolean): Match {
  return {
    pair_key: pairKey(a, b),
    entity_ids: [a, b],
    entities: [
      { id: a, type: "Person", value: a },
      { id: b, type: "Person", value: b },
    ],
    score: strong ? 0.9 : 0.5,
    strong,
    kind: "duplicate",
    connected: false,
    reasons: [],
  };
}

describe("pairKey", () => {
  it("is order independent and matches the backend format", () => {
    expect(pairKey("b", "a")).toBe("a:b");
    expect(pairKey("a", "b")).toBe("a:b");
  });
});

describe("strongPairKeys", () => {
  it("keeps only strong matches", () => {
    const keys = strongPairKeys([match("x", "y", true), match("p", "q", false)]);
    expect([...keys]).toEqual(["x:y"]);
    expect(keys.has(pairKey("y", "x"))).toBe(true);
  });
});

describe("snippetParts", () => {
  it("splits highlighted ranges", () => {
    expect(snippetParts("Jean Dupont, Lyon", [[5, 11]])).toEqual([
      { text: "Jean ", highlight: false },
      { text: "Dupont", highlight: true },
      { text: ", Lyon", highlight: false },
    ]);
  });

  it("clips overlapping and out-of-range ranges", () => {
    expect(snippetParts("abcdef", [[4, 99], [0, 2], [1, 3]])).toEqual([
      { text: "ab", highlight: true },
      { text: "c", highlight: true },
      { text: "d", highlight: false },
      { text: "ef", highlight: true },
    ]);
    expect(snippetParts("abc", [])).toEqual([{ text: "abc", highlight: false }]);
    expect(snippetParts("", [[0, 3]])).toEqual([]);
  });
});

describe("formatScore", () => {
  it("rounds to a clamped percentage", () => {
    expect(formatScore(0.874)).toBe("87%");
    expect(formatScore(1.2)).toBe("100%");
    expect(formatScore(-1)).toBe("0%");
  });
});
