import { describe, expect, it } from "vitest";

import type { Edge } from "../types/edge";
import type { Entity } from "../types/entity";
import {
  assignGenerations,
  buildFamilyTree,
  classifyRelation,
  extractFamily,
  formatLifespan,
  formatTreeDate,
  normalizeRelationLabel,
  orderGenerations,
  type FamilyTreeLayout,
} from "./familyTree";

let edgeSeq = 0;

function person(id: string, properties: Entity["properties"] = {}): Entity {
  return {
    id,
    type: "Person",
    value: id.toUpperCase(),
    properties,
    icon: "user",
    weight: 1,
    notes: "",
    tags: [],
    source: "manual",
    origin_source: "manual",
    project_id: "p1",
    created_at: "2026-01-01T00:00:00",
    updated_at: "2026-01-01T00:00:00",
  };
}

function org(id: string, name: string): Entity {
  return { ...person(id), type: "Organization" as Entity["type"], value: name };
}

function edge(source: string, label: string, target: string): Edge {
  edgeSeq += 1;
  return {
    id: `e${edgeSeq}`,
    source_id: source,
    target_id: target,
    label,
    weight: 1,
    properties: {},
    bidirectional: false,
    source_transform: "manual",
    project_id: "p1",
    created_at: "2026-01-01T00:00:00",
  };
}

function overlaps(layout: FamilyTreeLayout): [string, string] | null {
  const n = layout.nodes;
  for (let i = 0; i < n.length; i++) {
    for (let j = i + 1; j < n.length; j++) {
      const a = n[i];
      const b = n[j];
      const sepX = a.x + a.width <= b.x + 0.001 || b.x + b.width <= a.x + 0.001;
      const sepY = a.y + a.height <= b.y + 0.001 || b.y + b.height <= a.y + 0.001;
      if (!sepX && !sepY) return [a.id, b.id];
    }
  }
  return null;
}

function nodeOf(layout: FamilyTreeLayout, id: string) {
  const node = layout.nodes.find((n) => n.id === id);
  if (!node) throw new Error(`missing node ${id}`);
  return node;
}

describe("relation labels", () => {
  it("normalises case, spaces and dashes to snake case", () => {
    expect(normalizeRelationLabel("  Parent Of ")).toBe("parent_of");
    expect(normalizeRelationLabel("MARRIED-TO")).toBe("married_to");
    expect(normalizeRelationLabel("sibling__of")).toBe("sibling__of");
  });

  it.each([
    ["parent_of", "parent_of"],
    ["Parent of", "parent_of"],
    ["child_of", "child_of"],
    ["CHILD OF", "child_of"],
    ["married_to", "spouse"],
    ["Married To", "spouse"],
    ["spouse_of", "spouse"],
    ["spouse of", "spouse"],
    ["sibling_of", "sibling"],
    ["Sibling-Of", "sibling"],
    ["works_at", "org"],
    ["Member of", "org"],
  ])("classifies %s", (label, kind) => {
    expect(classifyRelation(label)).toBe(kind);
  });

  it("ignores unrelated labels", () => {
    expect(classifyRelation("knows")).toBeNull();
    expect(classifyRelation("")).toBeNull();
  });
});

describe("extractFamily", () => {
  it("keeps only Person ↔ Person family links and dedupes", () => {
    const entities = [person("a"), person("b"), person("c"), org("o", "Acme"), person("lonely")];
    const edges = [
      edge("a", "parent_of", "b"),
      edge("b", "Child Of", "a"), // same link, reversed form
      edge("a", "married_to", "c"),
      edge("c", "spouse_of", "a"), // duplicate couple
      edge("a", "parent_of", "o"), // not a person → ignored
      edge("b", "works_at", "o"),
      edge("b", "member_of", "o"), // same org once
      edge("a", "knows", "lonely"),
    ];
    const fam = extractFamily(entities, edges);
    expect([...fam.persons.keys()].sort()).toEqual(["a", "b", "c"]);
    expect(fam.parentChild).toEqual([["a", "b"]]);
    expect(fam.spouses).toEqual([["a", "c"]]);
    expect(fam.persons.get("b")!.orgs).toEqual(["Acme"]);
  });

  it("reports self links instead of keeping them", () => {
    const fam = extractFamily([person("a")], [edge("a", "parent_of", "a")]);
    expect(fam.persons.size).toBe(0);
    expect(fam.issues).toHaveLength(1);
  });

  it("reads birth/death dates and photo from properties", () => {
    const fam = extractFamily(
      [person("a", { birth_date: "1950-03-02", death_date: "2012", visual_image_url: "https://x/y.jpg" }), person("b")],
      [edge("a", "parent_of", "b")],
    );
    const a = fam.persons.get("a")!;
    expect(a.birth).toBe("1950-03-02");
    expect(a.death).toBe("2012");
    expect(a.imageUrl).toBe("https://x/y.jpg");
    expect(fam.persons.get("b")!.imageUrl).toBeNull();
  });
});

describe("assignGenerations", () => {
  it("puts parents above children and spouses on the same row", () => {
    const entities = ["gp", "p", "spouse", "kid1", "kid2", "inlawParent"].map((id) => person(id));
    const edges = [
      edge("gp", "parent_of", "p"),
      edge("p", "married_to", "spouse"),
      edge("p", "parent_of", "kid1"),
      edge("kid2", "child_of", "spouse"),
      edge("kid1", "sibling_of", "kid2"),
      edge("inlawParent", "parent_of", "spouse"),
    ];
    const gens = assignGenerations(extractFamily(entities, edges));
    const g = (id: string) => gens.generation.get(id)!;
    expect(g("gp")).toBe(0);
    expect(g("inlawParent")).toBe(0);
    expect(g("p")).toBe(1);
    expect(g("spouse")).toBe(1);
    expect(g("kid1")).toBe(2);
    expect(g("kid2")).toBe(2);
    expect(gens.issues).toEqual([]);
    expect(gens.componentCount).toBe(1);
  });

  it("aligns a spouse whose parents are unknown with the partner", () => {
    const entities = ["gp", "p", "spouse"].map((id) => person(id));
    const gens = assignGenerations(
      extractFamily(entities, [edge("gp", "parent_of", "p"), edge("spouse", "married_to", "p")]),
    );
    expect(gens.generation.get("spouse")).toBe(gens.generation.get("p"));
  });

  it("pulls in-law parents down next to their child", () => {
    // a → b → c (married to d) ; e → d. e must be on b's row, not on a's.
    const entities = ["a", "b", "c", "d", "e"].map((id) => person(id));
    const gens = assignGenerations(
      extractFamily(entities, [
        edge("a", "parent_of", "b"),
        edge("b", "parent_of", "c"),
        edge("c", "married_to", "d"),
        edge("e", "parent_of", "d"),
      ]),
    );
    expect(gens.generation.get("e")).toBe(gens.generation.get("b"));
  });

  it("breaks parent cycles and reports them", () => {
    const entities = ["a", "b", "c"].map((id) => person(id));
    const fam = extractFamily(entities, [
      edge("a", "parent_of", "b"),
      edge("b", "parent_of", "c"),
      edge("c", "parent_of", "a"),
    ]);
    const gens = assignGenerations(fam);
    expect(gens.issues.some((i) => i.startsWith("Cycle"))).toBe(true);
    expect(gens.parentChild.length).toBeLessThan(3);
    for (const [p, c] of gens.parentChild) {
      expect(gens.generation.get(p)!).toBeLessThan(gens.generation.get(c)!);
    }
  });

  it("drops a parent link between spouses (contradiction) with an issue", () => {
    const entities = ["a", "b"].map((id) => person(id));
    const gens = assignGenerations(
      extractFamily(entities, [edge("a", "married_to", "b"), edge("a", "parent_of", "b")]),
    );
    expect(gens.generation.get("a")).toBe(gens.generation.get("b"));
    expect(gens.parentChild).toEqual([]);
    expect(gens.issues).toHaveLength(1);
  });

  it("numbers disconnected families separately, each starting at row 0", () => {
    const entities = ["a", "b", "x", "y", "z"].map((id) => person(id));
    const gens = assignGenerations(
      extractFamily(entities, [edge("a", "parent_of", "b"), edge("x", "parent_of", "y"), edge("y", "parent_of", "z")]),
    );
    expect(gens.componentCount).toBe(2);
    expect(gens.generation.get("a")).toBe(0);
    expect(gens.generation.get("x")).toBe(0);
    expect(gens.generation.get("z")).toBe(2);
    expect(gens.component.get("a")).not.toBe(gens.component.get("x"));
  });
});

describe("orderGenerations", () => {
  it("keeps spouses adjacent in one block", () => {
    const entities = ["a", "b", "c", "d", "k"].map((id) => person(id));
    const fam = extractFamily(entities, [
      edge("a", "sibling_of", "c"),
      edge("a", "married_to", "b"),
      edge("c", "married_to", "d"),
      edge("a", "parent_of", "k"),
    ]);
    const order = orderGenerations(fam, assignGenerations(fam));
    const row = order[0][0];
    const blockWith = (id: string) => row.find((b) => b.members.includes(id))!;
    expect(blockWith("a")).toBe(blockWith("b"));
    expect(blockWith("c")).toBe(blockWith("d"));
    expect(blockWith("a")).not.toBe(blockWith("c"));
  });
});

describe("buildFamilyTree layout", () => {
  it("returns an empty layout without family links", () => {
    const layout = buildFamilyTree([person("a"), person("b")], [edge("a", "knows", "b")]);
    expect(layout.nodes).toEqual([]);
    expect(layout.connectors).toEqual([]);
    expect(layout.width).toBe(0);
  });

  const bigFamily = () => {
    const ids = ["g1", "g2", "g3", "g4", "p1", "p2", "p3", "p4", "p5", "c1", "c2", "c3", "c4", "c5", "x1", "x2"];
    const entities = ids.map((id) => person(id));
    const edges = [
      edge("g1", "married_to", "g2"),
      edge("g3", "married_to", "g4"),
      edge("g1", "parent_of", "p1"),
      edge("g2", "parent_of", "p1"),
      edge("g1", "parent_of", "p2"),
      edge("g2", "parent_of", "p3"),
      edge("g3", "parent_of", "p4"),
      edge("g4", "parent_of", "p4"),
      edge("p1", "married_to", "p4"),
      edge("p2", "married_to", "p5"),
      edge("p1", "parent_of", "c1"),
      edge("p4", "parent_of", "c1"),
      edge("c2", "child_of", "p1"),
      edge("c2", "sibling_of", "c3"),
      edge("p2", "parent_of", "c4"),
      edge("p5", "parent_of", "c5"),
      edge("x1", "sibling_of", "x2"),
    ];
    return { entities, edges };
  };

  it.each(["TB", "LR"] as const)("places cards without overlap (%s)", (orientation) => {
    const { entities, edges } = bigFamily();
    const layout = buildFamilyTree(entities, edges, { orientation });
    expect(layout.nodes).toHaveLength(16);
    expect(overlaps(layout)).toBeNull();
    expect(layout.componentCount).toBe(2);
    for (const n of layout.nodes) {
      expect(n.x).toBeGreaterThanOrEqual(-0.001);
      expect(n.y).toBeGreaterThanOrEqual(-0.001);
      expect(n.x + n.width).toBeLessThanOrEqual(layout.width + 0.001);
      expect(n.y + n.height).toBeLessThanOrEqual(layout.height + 0.001);
    }
  });

  it("stacks generations top → bottom in TB and left → right in LR", () => {
    const { entities, edges } = bigFamily();
    const tb = buildFamilyTree(entities, edges, { orientation: "TB" });
    expect(nodeOf(tb, "g1").y).toBeLessThan(nodeOf(tb, "p1").y);
    expect(nodeOf(tb, "p1").y).toBeLessThan(nodeOf(tb, "c1").y);
    expect(nodeOf(tb, "p1").y).toBe(nodeOf(tb, "p4").y);
    expect(tb.generationCount).toBe(3);

    const lr = buildFamilyTree(entities, edges, { orientation: "LR" });
    expect(nodeOf(lr, "g1").x).toBeLessThan(nodeOf(lr, "p1").x);
    expect(nodeOf(lr, "p1").x).toBe(nodeOf(lr, "p4").x);
  });

  it("draws only orthogonal connectors", () => {
    const { entities, edges } = bigFamily();
    const layout = buildFamilyTree(entities, edges);
    expect(layout.connectors.length).toBeGreaterThan(0);
    for (const c of layout.connectors) {
      expect(c.d.startsWith("M")).toBe(true);
      for (const seg of c.segments) {
        for (let i = 1; i < seg.length; i++) {
          const a = seg[i - 1];
          const b = seg[i];
          expect(Math.abs(a.x - b.x) < 0.001 || Math.abs(a.y - b.y) < 0.001).toBe(true);
        }
      }
    }
    const kinds = new Set(layout.connectors.map((c) => c.kind));
    expect(kinds).toEqual(new Set(["couple", "descent", "sibling"]));
  });

  it("centres an only child under a couple", () => {
    const entities = ["a", "b", "k"].map((id) => person(id));
    const layout = buildFamilyTree(entities, [
      edge("a", "married_to", "b"),
      edge("a", "parent_of", "k"),
      edge("b", "parent_of", "k"),
    ]);
    const a = nodeOf(layout, "a");
    const b = nodeOf(layout, "b");
    const k = nodeOf(layout, "k");
    const coupleMid = (Math.min(a.x, b.x) + Math.max(a.x, b.x) + a.width) / 2;
    expect(k.x + k.width / 2).toBeCloseTo(coupleMid, 1);
  });

  it("centres siblings with inferred parents under the couple", () => {
    // Only k1 has explicit parents; k2 is k1's sibling and shares them.
    const entities = ["a", "b", "k1", "k2"].map((id) => person(id));
    const layout = buildFamilyTree(entities, [
      edge("a", "married_to", "b"),
      edge("a", "parent_of", "k1"),
      edge("b", "parent_of", "k1"),
      edge("k2", "sibling_of", "k1"),
    ]);
    const a = nodeOf(layout, "a");
    const b = nodeOf(layout, "b");
    const k1 = nodeOf(layout, "k1");
    const k2 = nodeOf(layout, "k2");
    const coupleMid = (Math.min(a.x, b.x) + Math.max(a.x, b.x) + a.width) / 2;
    const kidsMid = (Math.min(k1.x, k2.x) + Math.max(k1.x, k2.x) + k1.width) / 2;
    expect(kidsMid).toBeCloseTo(coupleMid, 1);
    expect(layout.connectors.filter((c) => c.kind === "descent")).toHaveLength(1);
    expect(layout.connectors.some((c) => c.kind === "sibling")).toBe(false);
  });

  it("survives cycles and contradictions without throwing", () => {
    const entities = ["a", "b", "c", "d"].map((id) => person(id));
    const layout = buildFamilyTree(entities, [
      edge("a", "parent_of", "b"),
      edge("b", "parent_of", "a"),
      edge("c", "married_to", "d"),
      edge("c", "parent_of", "d"),
      edge("b", "sibling_of", "c"),
    ]);
    expect(layout.nodes).toHaveLength(4);
    expect(layout.issues.length).toBeGreaterThan(0);
    expect(overlaps(layout)).toBeNull();
  });

  it("handles a long chain and remarriage without overlap", () => {
    const ids = Array.from({ length: 12 }, (_, i) => `n${i}`);
    const entities = [...ids, "w1", "w2"].map((id) => person(id));
    const edges = ids.slice(1).map((id, i) => edge(ids[i], "parent_of", id));
    edges.push(edge("n5", "married_to", "w1"), edge("n5", "married_to", "w2"));
    const layout = buildFamilyTree(entities, edges);
    expect(layout.generationCount).toBe(12);
    expect(nodeOf(layout, "w1").y).toBe(nodeOf(layout, "n5").y);
    expect(overlaps(layout)).toBeNull();
  });
});

describe("lifespan formatting", () => {
  it("extracts years from dates", () => {
    expect(formatTreeDate("1950-03-02")).toBe("1950");
    expect(formatTreeDate("2 March 1950")).toBe("1950");
    expect(formatTreeDate("circa 19th c.")).toBe("circa 19th c.");
    expect(formatTreeDate(null)).toBeNull();
  });

  it("formats complete and partial lifespans", () => {
    expect(formatLifespan("1950-03-02", "2012-01-01")).toBe("1950 – 2012");
    expect(formatLifespan("1950", null)).toBe("1950 –");
    expect(formatLifespan(null, "2012")).toBe("– 2012");
    expect(formatLifespan(null, null)).toBeNull();
  });
});
