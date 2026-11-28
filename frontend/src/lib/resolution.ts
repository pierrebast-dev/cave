import type { Match } from "@/types/resolution";

/** Order-independent key of an entity pair, same format as the backend (`"<a>:<b>"`, a < b). */
export function pairKey(a: string, b: string): string {
  return a < b ? `${a}:${b}` : `${b}:${a}`;
}

/** Pair keys of the strong matches: edges between these entities are drawn thicker. */
export function strongPairKeys(matches: readonly Match[]): Set<string> {
  const keys = new Set<string>();
  for (const m of matches) {
    if (m.strong) keys.add(pairKey(m.entity_ids[0], m.entity_ids[1]));
  }
  return keys;
}

export interface SnippetPart {
  text: string;
  highlight: boolean;
}

/**
 * Split a search snippet into plain / highlighted parts from `[start, end)` ranges.
 * Overlapping or out-of-range ranges are clipped, so bad input never throws.
 */
export function snippetParts(snippet: string, highlights: readonly (readonly [number, number])[]): SnippetPart[] {
  const ranges = [...highlights]
    .map(([a, b]) => [Math.max(0, a), Math.min(snippet.length, b)] as const)
    .filter(([a, b]) => b > a)
    .sort((x, y) => x[0] - y[0]);
  const parts: SnippetPart[] = [];
  let cursor = 0;
  for (const [a, b] of ranges) {
    const start = Math.max(a, cursor);
    if (b <= start) continue;
    if (start > cursor) parts.push({ text: snippet.slice(cursor, start), highlight: false });
    parts.push({ text: snippet.slice(start, b), highlight: true });
    cursor = b;
  }
  if (cursor < snippet.length) parts.push({ text: snippet.slice(cursor), highlight: false });
  return parts;
}

/** Score as a whole percentage ("87%"). */
export function formatScore(score: number): string {
  return `${Math.round(Math.max(0, Math.min(1, score)) * 100)}%`;
}
