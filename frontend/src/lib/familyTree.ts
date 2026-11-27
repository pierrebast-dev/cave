/**
 * Family tree (genealogy) layout — pure functions, no DOM, no dependencies.
 *
 * Pipeline (each step is exported and unit-tested):
 *   1. extractFamily      entities + edges → Person nodes and parent/spouse/sibling pairs
 *   2. assignGenerations  parents above children, spouses & siblings on the same row;
 *                         cycles / contradictions are broken (and reported), never thrown
 *   3. orderGenerations   barycenter sweeps to reduce crossings, couples kept adjacent
 *   4. layoutFamilyTree   coordinates (cards 180×64, gaps 32/72) + orthogonal connectors;
 *                         disconnected families are placed side by side
 *
 * Coordinates are computed on two abstract axes — "main" (generation direction) and
 * "cross" (within a generation) — then mapped to x/y for the chosen orientation, so the
 * top-down and left-right layouts share one implementation.
 */
import type { Edge } from "../types/edge";
import type { Confidence, Entity, PropertyValue } from "../types/entity";

// ── Types ───────────────────────────────────────────────────────────────────

export type TreeOrientation = "TB" | "LR";

export interface TreePerson {
  id: string;
  name: string;
  birth: string | null;
  death: string | null;
  imageUrl: string | null;
  confidence?: Confidence;
  projectId: string | null;
  /** Organisation names from works_at / member_of links (chip on the card). */
  orgs: string[];
}

export type FamilyRelation = "parent" | "spouse" | "sibling";

export interface FamilyGraph {
  /** Persons that take part in at least one family relation, in input order. */
  persons: Map<string, TreePerson>;
  /** [parentId, childId] pairs (deduplicated). */
  parentChild: [string, string][];
  /** Unordered spouse pairs (deduplicated, stored as [a, b] with a < b). */
  spouses: [string, string][];
  /** Unordered sibling pairs (deduplicated, stored as [a, b] with a < b). */
  siblings: [string, string][];
  issues: string[];
}

export interface GenerationResult {
  /** Generation per person, 0 = oldest row of its component. */
  generation: Map<string, number>;
  /** Connected family component index per person (0-based, input order). */
  component: Map<string, number>;
  componentCount: number;
  /** Parent links actually honoured by the layout (cycle/contradiction links dropped). */
  parentChild: [string, string][];
  issues: string[];
}

export interface Point {
  x: number;
  y: number;
}

export interface TreeNodeLayout {
  id: string;
  person: TreePerson;
  x: number;
  y: number;
  width: number;
  height: number;
  generation: number;
  component: number;
}

export type TreeConnectorKind = "couple" | "descent" | "sibling";

export interface TreeConnector {
  id: string;
  kind: TreeConnectorKind;
  /** Orthogonal polylines (consecutive points share x or y). */
  segments: Point[][];
  /** SVG path data for `segments`. */
  d: string;
}

export interface FamilyTreeLayout {
  nodes: TreeNodeLayout[];
  connectors: TreeConnector[];
  width: number;
  height: number;
  generationCount: number;
  componentCount: number;
  issues: string[];
}

export interface FamilyTreeOptions {
  orientation?: TreeOrientation;
  cardWidth?: number;
  cardHeight?: number;
  /** Gap between cards of the same generation. */
  hGap?: number;
  /** Gap between generations. */
  vGap?: number;
  /** Gap between disconnected families. */
  componentGap?: number;
}

export const CARD_WIDTH = 180;
export const CARD_HEIGHT = 64;
export const H_GAP = 32;
export const V_GAP = 72;
/** Generation depth cap: deeper chains are clamped (and reported). */
export const MAX_GENERATIONS = 64;

// ── Labels ──────────────────────────────────────────────────────────────────

/** Normalise an edge label: case-insensitive, spaces / dashes ≡ underscores. */
export function normalizeRelationLabel(label: string): string {
  return label.trim().toLowerCase().replace(/[\s-]+/g, "_");
}

type RelationKind = "parent_of" | "child_of" | "spouse" | "sibling" | "org";

const RELATION_ALIASES: Record<string, RelationKind> = {
  parent_of: "parent_of",
  father_of: "parent_of",
  mother_of: "parent_of",
  child_of: "child_of",
  son_of: "child_of",
  daughter_of: "child_of",
  married_to: "spouse",
  spouse_of: "spouse",
  sibling_of: "sibling",
  brother_of: "sibling",
  sister_of: "sibling",
  works_at: "org",
  member_of: "org",
};

export function classifyRelation(label: string): RelationKind | null {
  return RELATION_ALIASES[normalizeRelationLabel(label)] ?? null;
}

// ── Person helpers ──────────────────────────────────────────────────────────

function stringProp(props: Record<string, PropertyValue> | undefined, keys: string[]): string | null {
  if (!props) return null;
  for (const key of keys) {
    const value = props[key];
    if (typeof value === "string" && value.trim()) return value.trim();
    if (typeof value === "number" && Number.isFinite(value)) return String(value);
  }
  return null;
}

/** Year if the date contains a 4-digit one ("1950-03-02" → "1950"), else the raw text. */
export function formatTreeDate(value: string | null): string | null {
  if (!value) return null;
  const year = /\b(\d{4})\b/.exec(value);
  return year ? year[1] : value;
}

/** "1950 – 2012", "1950 –", "– 2012", or null when no date is known. */
export function formatLifespan(birth: string | null, death: string | null): string | null {
  const b = formatTreeDate(birth);
  const d = formatTreeDate(death);
  if (b && d) return `${b} – ${d}`;
  if (b) return `${b} –`;
  if (d) return `– ${d}`;
  return null;
}

function toTreePerson(entity: Entity): TreePerson {
  const props = entity.properties ?? {};
  return {
    id: entity.id,
    name: entity.value,
    birth: stringProp(props, ["birth_date", "birthdate", "date_of_birth", "born"]),
    death: stringProp(props, ["death_date", "deathdate", "date_of_death", "died"]),
    imageUrl: stringProp(props, ["visual_image_url"]),
    confidence: entity.confidence,
    projectId: entity.project_id ?? null,
    orgs: [],
  };
}

// ── 1. Extraction ───────────────────────────────────────────────────────────

function pairKey(a: string, b: string): [string, string] {
  return a < b ? [a, b] : [b, a];
}

/** Pull Person entities and their family relations out of the investigation graph. */
export function extractFamily(entities: Iterable<Entity>, edges: Iterable<Edge>): FamilyGraph {
  const byId = new Map<string, Entity>();
  for (const e of entities) byId.set(e.id, e);

  const issues: string[] = [];
  const parentSeen = new Set<string>();
  const spouseSeen = new Set<string>();
  const siblingSeen = new Set<string>();
  const parentChild: [string, string][] = [];
  const spouses: [string, string][] = [];
  const siblings: [string, string][] = [];
  const orgsByPerson = new Map<string, string[]>();
  const involved = new Set<string>();

  const isPerson = (id: string) => byId.get(id)?.type === "Person";
  const name = (id: string) => byId.get(id)?.value ?? id;

  for (const edge of edges) {
    const kind = classifyRelation(edge.label ?? "");
    if (!kind) continue;
    const { source_id: s, target_id: t } = edge;
    if (!byId.has(s) || !byId.has(t)) continue;

    if (kind === "org") {
      if (!isPerson(s) || isPerson(t)) continue;
      const list = orgsByPerson.get(s) ?? [];
      const org = name(t);
      if (!list.includes(org)) list.push(org);
      orgsByPerson.set(s, list);
      continue;
    }

    if (!isPerson(s) || !isPerson(t)) continue;
    if (s === t) {
      issues.push(`Ignored self-referencing “${edge.label}” on ${name(s)}.`);
      continue;
    }

    if (kind === "parent_of" || kind === "child_of") {
      const [p, c] = kind === "parent_of" ? [s, t] : [t, s];
      const key = `${p}→${c}`;
      if (parentSeen.has(key)) continue;
      parentSeen.add(key);
      parentChild.push([p, c]);
    } else {
      const [a, b] = pairKey(s, t);
      const key = `${a}|${b}`;
      const seen = kind === "spouse" ? spouseSeen : siblingSeen;
      if (seen.has(key)) continue;
      seen.add(key);
      (kind === "spouse" ? spouses : siblings).push([a, b]);
    }
    involved.add(s);
    involved.add(t);
  }

  const persons = new Map<string, TreePerson>();
  for (const entity of byId.values()) {
    if (!involved.has(entity.id)) continue;
    const person = toTreePerson(entity);
    person.orgs = orgsByPerson.get(entity.id) ?? [];
    persons.set(entity.id, person);
  }

  return { persons, parentChild, spouses, siblings, issues };
}

// ── Union-find ──────────────────────────────────────────────────────────────

class UnionFind {
  private parent = new Map<string, string>();
  find(x: string): string {
    let root = this.parent.get(x) ?? x;
    if (root !== x) {
      root = this.find(root);
      this.parent.set(x, root);
    }
    return root;
  }
  union(a: string, b: string) {
    const ra = this.find(a);
    const rb = this.find(b);
    if (ra !== rb) this.parent.set(rb, ra);
  }
}

// ── 2. Generations ──────────────────────────────────────────────────────────

/**
 * Generation per person. Spouses and siblings are merged into "rank groups" that must
 * share a row; parent links become group → group constraints solved by longest path.
 * Contradictions (parent of own spouse/sibling) and cycles drop links instead of looping.
 */
export function assignGenerations(family: FamilyGraph): GenerationResult {
  const ids = [...family.persons.keys()];
  const issues: string[] = [];
  const name = (id: string) => family.persons.get(id)?.name ?? id;

  const rank = new UnionFind();
  for (const [a, b] of family.spouses) rank.union(a, b);
  for (const [a, b] of family.siblings) rank.union(a, b);

  // Group graph (insertion-ordered for determinism).
  const groups: string[] = [];
  const groupSet = new Set<string>();
  for (const id of ids) {
    const g = rank.find(id);
    if (!groupSet.has(g)) {
      groupSet.add(g);
      groups.push(g);
    }
  }
  const childrenOf = new Map<string, Set<string>>(groups.map((g) => [g, new Set()]));
  const parentsOf = new Map<string, Set<string>>(groups.map((g) => [g, new Set()]));
  const edgeLinks = new Map<string, [string, string][]>();

  for (const [p, c] of family.parentChild) {
    const gp = rank.find(p);
    const gc = rank.find(c);
    if (gp === gc) {
      issues.push(`${name(p)} is linked as parent of ${name(c)} but also as spouse/sibling — parent link ignored.`);
      continue;
    }
    childrenOf.get(gp)!.add(gc);
    parentsOf.get(gc)!.add(gp);
    const k = `${gp}→${gc}`;
    edgeLinks.set(k, [...(edgeLinks.get(k) ?? []), [p, c]]);
  }

  // Kahn topological sort; when stuck (cycle), cut the incoming links of one group.
  const indeg = new Map(groups.map((g) => [g, parentsOf.get(g)!.size]));
  const topo: string[] = [];
  const done = new Set<string>();
  const queue = groups.filter((g) => indeg.get(g) === 0);
  const dropped = new Set<string>();
  while (topo.length < groups.length) {
    if (queue.length === 0) {
      const stuck = groups.filter((g) => !done.has(g));
      let pick = stuck[0];
      for (const g of stuck) if (indeg.get(g)! < indeg.get(pick)!) pick = g;
      for (const gp of [...parentsOf.get(pick)!]) {
        if (done.has(gp)) continue;
        parentsOf.get(pick)!.delete(gp);
        childrenOf.get(gp)!.delete(pick);
        for (const [p, c] of edgeLinks.get(`${gp}→${pick}`) ?? []) {
          dropped.add(`${p}→${c}`);
          issues.push(`Cycle in parent links: ${name(p)} → ${name(c)} ignored.`);
        }
      }
      indeg.set(pick, 0);
      queue.push(pick);
    }
    const g = queue.shift()!;
    if (done.has(g)) continue;
    done.add(g);
    topo.push(g);
    for (const child of childrenOf.get(g)!) {
      indeg.set(child, indeg.get(child)! - 1);
      if (indeg.get(child) === 0) queue.push(child);
    }
  }

  // Longest path from the roots, capped.
  const gen = new Map<string, number>();
  let capped = false;
  for (const g of topo) {
    let value = 0;
    for (const p of parentsOf.get(g)!) value = Math.max(value, (gen.get(p) ?? 0) + 1);
    if (value > MAX_GENERATIONS - 1) {
      value = MAX_GENERATIONS - 1;
      capped = true;
    }
    gen.set(g, value);
  }
  if (capped) issues.push(`Family deeper than ${MAX_GENERATIONS} generations — deepest rows clamped.`);

  // Pull parents down next to their children (in-laws' parents shouldn't float at row 0).
  for (let i = topo.length - 1; i >= 0; i--) {
    const g = topo[i];
    const kids = childrenOf.get(g)!;
    if (kids.size === 0) continue;
    let minChild = Infinity;
    for (const c of kids) minChild = Math.min(minChild, gen.get(c)!);
    gen.set(g, Math.max(gen.get(g)!, minChild - 1));
  }

  // Connected components over every family relation.
  const comp = new UnionFind();
  for (const [a, b] of family.spouses) comp.union(a, b);
  for (const [a, b] of family.siblings) comp.union(a, b);
  for (const [p, c] of family.parentChild) comp.union(p, c);
  const componentIndex = new Map<string, number>();
  const component = new Map<string, number>();
  for (const id of ids) {
    const root = comp.find(id);
    if (!componentIndex.has(root)) componentIndex.set(root, componentIndex.size);
    component.set(id, componentIndex.get(root)!);
  }

  // Normalise each component so its oldest row is 0.
  const minByComp = new Map<number, number>();
  for (const id of ids) {
    const c = component.get(id)!;
    const g = gen.get(rank.find(id))!;
    minByComp.set(c, Math.min(minByComp.get(c) ?? Infinity, g));
  }
  const generation = new Map<string, number>();
  for (const id of ids) {
    generation.set(id, gen.get(rank.find(id))! - minByComp.get(component.get(id)!)!);
  }

  const parentChild = family.parentChild.filter(([p, c]) => {
    if (dropped.has(`${p}→${c}`)) return false;
    return rank.find(p) !== rank.find(c) && generation.get(p)! < generation.get(c)!;
  });

  return { generation, component, componentCount: componentIndex.size, parentChild, issues };
}

// ── 3. Ordering ─────────────────────────────────────────────────────────────

interface Block {
  /** Members left → right; spouses are always within one block. */
  members: string[];
}

/** Rows of blocks per component: result[component][generation] = blocks. */
export type GenerationOrder = Block[][][];

function arrangeSpouseBlock(members: string[], spouseAdj: Map<string, Set<string>>): string[] {
  if (members.length <= 2) return members;
  // Hub (most spouses) in the middle, partners split on both sides — remarriage reads A · hub · B.
  let hub = members[0];
  for (const m of members) if ((spouseAdj.get(m)?.size ?? 0) > (spouseAdj.get(hub)?.size ?? 0)) hub = m;
  const rest = members.filter((m) => m !== hub);
  const half = Math.ceil(rest.length / 2);
  return [...rest.slice(0, half), hub, ...rest.slice(half)];
}

function mean(values: number[]): number | null {
  if (values.length === 0) return null;
  return values.reduce((s, v) => s + v, 0) / values.length;
}

/**
 * Order persons within each generation: spouses form contiguous blocks, then a few
 * barycenter sweeps (down, up, down) sort blocks by their parents'/children's positions.
 */
export function orderGenerations(family: FamilyGraph, gens: GenerationResult): GenerationOrder {
  const spouseAdj = new Map<string, Set<string>>();
  const spouseUF = new UnionFind();
  for (const [a, b] of family.spouses) {
    spouseUF.union(a, b);
    if (!spouseAdj.has(a)) spouseAdj.set(a, new Set());
    if (!spouseAdj.has(b)) spouseAdj.set(b, new Set());
    spouseAdj.get(a)!.add(b);
    spouseAdj.get(b)!.add(a);
  }
  const siblingUF = new UnionFind();
  for (const [a, b] of family.siblings) siblingUF.union(a, b);

  const parents = new Map<string, string[]>();
  const children = new Map<string, string[]>();
  for (const [p, c] of gens.parentChild) {
    parents.set(c, [...(parents.get(c) ?? []), p]);
    children.set(p, [...(children.get(p) ?? []), c]);
  }

  // Build blocks per component / generation, initial order grouped by sibling class.
  const result: GenerationOrder = Array.from({ length: gens.componentCount }, () => []);
  const blockOf = new Map<string, string>();
  const rows = new Map<string, Map<string, string[]>>(); // "comp:gen" → blockRoot → members
  for (const id of family.persons.keys()) {
    const key = `${gens.component.get(id)}:${gens.generation.get(id)}`;
    const root = spouseUF.find(id);
    blockOf.set(id, root);
    if (!rows.has(key)) rows.set(key, new Map());
    const row = rows.get(key)!;
    row.set(root, [...(row.get(root) ?? []), id]);
  }
  for (const [key, row] of rows) {
    const [c, g] = key.split(":").map(Number);
    const blocks = [...row.values()].map((members) => ({ members: arrangeSpouseBlock(members, spouseAdj) }));
    const firstIndex = new Map<string, number>();
    blocks.forEach((b, i) => {
      const sib = siblingUF.find(b.members[0]);
      if (!firstIndex.has(sib)) firstIndex.set(sib, i);
    });
    blocks.sort(
      (a, b) =>
        firstIndex.get(siblingUF.find(a.members[0]))! - firstIndex.get(siblingUF.find(b.members[0]))!,
    );
    while (result[c].length <= g) result[c].push([]);
    result[c][g] = blocks;
  }

  const position = new Map<string, number>();
  const indexRow = (row: Block[]) => {
    let i = 0;
    for (const block of row) for (const m of block.members) position.set(m, i++);
  };
  for (const comp of result) for (const row of comp) indexRow(row);

  const sweep = (row: Block[], neighbours: Map<string, string[]>) => {
    const keyed = row.map((block, index) => {
      const perMember = block.members.map((m) =>
        mean((neighbours.get(m) ?? []).map((n) => position.get(n)!).filter((v) => v !== undefined)),
      );
      const known = perMember.filter((v): v is number => v !== null);
      // Flip a block so the member with the leftmost relatives sits on the left.
      const first = perMember[0];
      const last = perMember[perMember.length - 1];
      if (block.members.length > 1 && first !== null && last !== null && first > last) {
        block.members.reverse();
      }
      const own = mean(block.members.map((m) => position.get(m)!)) ?? index;
      return { block, key: mean(known) ?? own, index };
    });
    keyed.sort((a, b) => a.key - b.key || a.index - b.index);
    row.splice(0, row.length, ...keyed.map((k) => k.block));
    indexRow(row);
  };

  for (let pass = 0; pass < 3; pass++) {
    for (const comp of result) {
      if (pass % 2 === 0) {
        for (let g = 1; g < comp.length; g++) sweep(comp[g], parents);
      } else {
        for (let g = comp.length - 2; g >= 0; g--) sweep(comp[g], children);
      }
    }
  }
  return result;
}

// ── 4. Coordinates & connectors ─────────────────────────────────────────────

interface Slot {
  /** Cross-axis left edge. */
  cross: number;
  gen: number;
  comp: number;
}

/**
 * Place blocks of one row as close as possible to their desired left edges without
 * overlap or reordering (pool-adjacent-violators: overlapping blocks merge into a
 * cluster placed at the mean of their desired positions).
 */
function packRow(widths: number[], desired: number[], gap: number): number[] {
  interface Cluster {
    first: number;
    last: number;
    width: number;
    sum: number; // Σ (desired_i − offset_i)
    count: number;
    left: number;
  }
  const clusters: Cluster[] = [];
  for (let i = 0; i < widths.length; i++) {
    let cur: Cluster = { first: i, last: i, width: widths[i], sum: desired[i], count: 1, left: desired[i] };
    while (clusters.length > 0) {
      const prev = clusters[clusters.length - 1];
      if (prev.left + prev.width + gap <= cur.left) break;
      clusters.pop();
      const offset = prev.width + gap;
      const merged: Cluster = {
        first: prev.first,
        last: cur.last,
        width: prev.width + gap + cur.width,
        sum: prev.sum + (cur.sum - offset * cur.count),
        count: prev.count + cur.count,
        left: 0,
      };
      merged.left = merged.sum / merged.count;
      cur = merged;
    }
    clusters.push(cur);
  }
  const out: number[] = new Array(widths.length);
  for (const cl of clusters) {
    let x = cl.left;
    for (let i = cl.first; i <= cl.last; i++) {
      out[i] = x;
      x += widths[i] + gap;
    }
  }
  return out;
}

function pathData(segments: Point[][]): string {
  const r = (v: number) => Math.round(v * 10) / 10;
  return segments
    .filter((s) => s.length >= 2)
    .map((s) => s.map((p, i) => `${i === 0 ? "M" : "L"}${r(p.x)} ${r(p.y)}`).join(" "))
    .join(" ");
}

/** Full pipeline: graph entities + edges → positioned cards and connectors. */
export function buildFamilyTree(
  entities: Iterable<Entity>,
  edges: Iterable<Edge>,
  options: FamilyTreeOptions = {},
): FamilyTreeLayout {
  return layoutFamilyTree(extractFamily(entities, edges), options);
}

export function layoutFamilyTree(family: FamilyGraph, options: FamilyTreeOptions = {}): FamilyTreeLayout {
  const orientation = options.orientation ?? "TB";
  const cardW = options.cardWidth ?? CARD_WIDTH;
  const cardH = options.cardHeight ?? CARD_HEIGHT;
  const hGap = options.hGap ?? H_GAP;
  const vGap = options.vGap ?? V_GAP;
  const compGap = options.componentGap ?? hGap * 2;

  if (family.persons.size === 0) {
    return { nodes: [], connectors: [], width: 0, height: 0, generationCount: 0, componentCount: 0, issues: [...family.issues] };
  }

  const gens = assignGenerations(family);
  const order = orderGenerations(family, gens);

  // Abstract axes: cross = within a generation, main = across generations.
  const crossSize = orientation === "TB" ? cardW : cardH;
  const mainSize = orientation === "TB" ? cardH : cardW;
  const crossGap = hGap;
  const mainStep = mainSize + vGap;

  const parents = new Map<string, string[]>();
  for (const [p, c] of gens.parentChild) parents.set(c, [...(parents.get(c) ?? []), p]);

  // Effective parents: own parents, else those of a sibling (siblings share parents).
  const siblingUF = new UnionFind();
  for (const [a, b] of family.siblings) siblingUF.union(a, b);
  const siblingClasses = new Map<string, string[]>();
  for (const id of family.persons.keys()) {
    const root = siblingUF.find(id);
    siblingClasses.set(root, [...(siblingClasses.get(root) ?? []), id]);
  }
  const effectiveParents = new Map<string, string[]>();
  for (const id of family.persons.keys()) {
    let ps = parents.get(id) ?? [];
    if (ps.length === 0) {
      const mates = siblingClasses.get(siblingUF.find(id)) ?? [];
      const withParents = mates.find((m) => (parents.get(m)?.length ?? 0) > 0);
      if (withParents) {
        ps = (parents.get(withParents) ?? []).filter((p) => gens.generation.get(p)! < gens.generation.get(id)!);
      }
    }
    if (ps.length > 0) effectiveParents.set(id, [...new Set(ps)].sort());
  }
  // Placement uses the effective links so inferred children sit under their parents too.
  const children = new Map<string, string[]>();
  for (const [c, ps] of effectiveParents) for (const p of ps) children.set(p, [...(children.get(p) ?? []), c]);

  const slots = new Map<string, Slot>();
  const center = (id: string) => slots.get(id)!.cross + crossSize / 2;
  const blockWidth = (b: Block) => b.members.length * crossSize + (b.members.length - 1) * crossGap;

  let compOffset = 0;
  order.forEach((rows, compIndex) => {
    // Initial packing.
    rows.forEach((row, g) => {
      let x = 0;
      for (const block of row) {
        block.members.forEach((m, i) => slots.set(m, { cross: x + i * (crossSize + crossGap), gen: g, comp: compIndex }));
        x += blockWidth(block) + crossGap;
      }
    });

    const placeRow = (row: Block[], neighbours: Map<string, string[]>) => {
      const widths = row.map(blockWidth);
      const desired = row.map((block) => {
        const wants: number[] = [];
        block.members.forEach((m, i) => {
          const target = mean((neighbours.get(m) ?? []).filter((n) => slots.has(n)).map(center));
          if (target !== null) wants.push(target - crossSize / 2 - i * (crossSize + crossGap));
        });
        return mean(wants) ?? slots.get(block.members[0])!.cross;
      });
      const lefts = packRow(widths, desired, crossGap);
      row.forEach((block, bi) => {
        block.members.forEach((m, i) => {
          slots.get(m)!.cross = lefts[bi] + i * (crossSize + crossGap);
        });
      });
    };

    for (let pass = 0; pass < 4; pass++) {
      if (pass % 2 === 0) for (let g = 1; g < rows.length; g++) placeRow(rows[g], effectiveParents);
      else for (let g = rows.length - 2; g >= 0; g--) placeRow(rows[g], children);
    }
    // Final top-down pass so children sit centred under their parents.
    for (let g = 1; g < rows.length; g++) placeRow(rows[g], effectiveParents);

    // Normalise and shift this component to the right of the previous one.
    let min = Infinity;
    let max = -Infinity;
    for (const row of rows) for (const b of row) for (const m of b.members) {
      min = Math.min(min, slots.get(m)!.cross);
      max = Math.max(max, slots.get(m)!.cross + crossSize);
    }
    for (const row of rows) for (const b of row) for (const m of b.members) {
      slots.get(m)!.cross += compOffset - min;
    }
    compOffset += max - min + compGap;
  });

  // Map abstract (cross, main) → (x, y).
  const toPoint = (cross: number, main: number): Point =>
    orientation === "TB" ? { x: cross, y: main } : { x: main, y: cross };

  const mainStart = (id: string) => slots.get(id)!.gen * mainStep;
  const mainEnd = (id: string) => mainStart(id) + mainSize;
  const mainMid = (id: string) => mainStart(id) + mainSize / 2;

  const nodes: TreeNodeLayout[] = [];
  let generationCount = 0;
  for (const [id, person] of family.persons) {
    const slot = slots.get(id)!;
    const p = toPoint(slot.cross, slot.gen * mainStep);
    generationCount = Math.max(generationCount, slot.gen + 1);
    nodes.push({
      id,
      person,
      x: p.x,
      y: p.y,
      width: cardW,
      height: cardH,
      generation: slot.gen,
      component: slot.comp,
    });
  }

  // Adjacency within rows (to know whether a couple line can be straight).
  const rowIndex = new Map<string, number>();
  for (const rows of order) for (const row of rows) {
    let i = 0;
    for (const b of row) for (const m of b.members) rowIndex.set(m, i++);
  }
  const adjacent = (a: string, b: string) =>
    slots.get(a)!.gen === slots.get(b)!.gen &&
    slots.get(a)!.comp === slots.get(b)!.comp &&
    Math.abs(rowIndex.get(a)! - rowIndex.get(b)!) === 1;

  const connectors: TreeConnector[] = [];
  const push = (id: string, kind: TreeConnectorKind, abstract: [number, number][][]) => {
    const segments = abstract.map((s) => s.map(([c, m]) => toPoint(c, m)));
    connectors.push({ id, kind, segments, d: pathData(segments) });
  };

  const coupleSegment = (a: string, b: string): [number, number][] => {
    const [l, r] = slots.get(a)!.cross <= slots.get(b)!.cross ? [a, b] : [b, a];
    if (adjacent(l, r)) {
      const m = mainMid(l);
      return [
        [slots.get(l)!.cross + crossSize, m],
        [slots.get(r)!.cross, m],
      ];
    }
    // Not neighbours (e.g. both ex-partners of a hub): route over the row.
    const up = mainStart(l) - vGap / 4;
    return [
      [center(l), mainStart(l)],
      [center(l), up],
      [center(r), up],
      [center(r), mainStart(r)],
    ];
  };

  const spouseKeys = new Set<string>();
  for (const [a, b] of family.spouses) {
    spouseKeys.add(`${a}|${b}`);
    push(`couple:${a}|${b}`, "couple", [coupleSegment(a, b)]);
  }

  // Descent: one connector per parent set.
  const families = new Map<string, { parents: string[]; children: string[] }>();
  for (const [child, ps] of effectiveParents) {
    const key = ps.join("+");
    if (!families.has(key)) families.set(key, { parents: ps, children: [] });
    families.get(key)!.children.push(child);
  }
  for (const [key, fam] of families) {
    const segments: [number, number][][] = [];
    const deepest = fam.parents.reduce((a, b) => (slots.get(b)!.gen > slots.get(a)!.gen ? b : a));
    const sameRow = fam.parents.filter((p) => slots.get(p)!.gen === slots.get(deepest)!.gen);
    let sourceCross: number;
    let sourceMain: number;
    if (sameRow.length >= 2) {
      const sorted = [...sameRow].sort((a, b) => slots.get(a)!.cross - slots.get(b)!.cross);
      const l = sorted[0];
      const r = sorted[sorted.length - 1];
      // Drop from the middle of the couple line (or of a join line for unmarried co-parents).
      sourceCross = (slots.get(l)!.cross + crossSize + slots.get(r)!.cross) / 2;
      sourceMain = mainMid(l);
      const [a, b] = pairKey(l, r);
      if (!spouseKeys.has(`${a}|${b}`)) segments.push(coupleSegment(l, r));
      if (!adjacent(l, r)) {
        sourceCross = (center(l) + center(r)) / 2;
        sourceMain = mainEnd(l);
      }
    } else {
      sourceCross = center(deepest);
      sourceMain = mainEnd(deepest);
    }
    const bus = mainEnd(deepest) + vGap / 2;
    const kids = fam.children;
    const crosses = [sourceCross, ...kids.map(center)];
    segments.push([
      [sourceCross, sourceMain],
      [sourceCross, bus],
    ]);
    const lo = Math.min(...crosses);
    const hi = Math.max(...crosses);
    if (hi - lo > 0.01) {
      segments.push([
        [lo, bus],
        [hi, bus],
      ]);
    }
    for (const k of kids) {
      segments.push([
        [center(k), bus],
        [center(k), mainStart(k)],
      ]);
    }
    push(`descent:${key}`, "descent", segments);
  }

  // Siblings with no known parent: a bracket above them (an "unknown parent" bar).
  for (const [root, members] of siblingClasses) {
    const orphans = members.filter((m) => !effectiveParents.has(m));
    if (orphans.length < 2) continue;
    const bus = Math.min(...orphans.map(mainStart)) - vGap / 2;
    const segments: [number, number][][] = [];
    const crosses = orphans.map(center);
    segments.push([
      [Math.min(...crosses), bus],
      [Math.max(...crosses), bus],
    ]);
    for (const m of orphans) {
      segments.push([
        [center(m), bus],
        [center(m), mainStart(m)],
      ]);
    }
    push(`sibling:${root}`, "sibling", segments);
  }

  let width = 0;
  let height = 0;
  for (const n of nodes) {
    width = Math.max(width, n.x + n.width);
    height = Math.max(height, n.y + n.height);
  }

  return {
    nodes,
    connectors,
    width,
    height,
    generationCount,
    componentCount: gens.componentCount,
    issues: [...family.issues, ...gens.issues],
  };
}
