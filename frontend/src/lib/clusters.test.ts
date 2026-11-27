import { describe, expect, it } from "vitest";

import type { Cluster } from "../types/cluster";
import {
  applyAddMembers,
  applyRemoveMembers,
  CLUSTER_COLORS,
  clusterIndex,
  DEFAULT_CLUSTER_COLOR,
  isClusterNameTaken,
  liveMembers,
  nextClusterColor,
  nextClusterName,
  normalizeClusterColor,
} from "./clusters";

function cluster(id: string, name: string, entityIds: string[] = [], color = "#8E8E93"): Cluster {
  return {
    id,
    project_id: "p",
    name,
    color,
    collapsed: false,
    entity_ids: entityIds,
    notes: "",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

describe("cluster helpers", () => {
  it("normalises colours like the backend (upper-case #RRGGBB, default otherwise)", () => {
    expect(normalizeClusterColor("#7fa7d9")).toBe("#7FA7D9");
    expect(normalizeClusterColor("red")).toBe(DEFAULT_CLUSTER_COLOR);
    expect(CLUSTER_COLORS.every((c) => /^#[0-9A-F]{6}$/.test(c))).toBe(true);
  });

  it("checks names case-insensitively, ignoring the cluster being renamed", () => {
    const list = [cluster("a", "Famille Martin")];

    expect(isClusterNameTaken(list, "  famille martin ")).toBe(true);
    expect(isClusterNameTaken(list, "Famille Martin", "a")).toBe(false);
    expect(isClusterNameTaken(list, "Other")).toBe(false);
  });

  it("suggests the first free name and an unused palette colour", () => {
    const list = [cluster("a", "Cluster 2", [], CLUSTER_COLORS[1])];

    expect(nextClusterName(list)).toBe("Cluster 3");
    expect(nextClusterName([])).toBe("Cluster 1");
    expect(nextClusterColor(list)).toBe(CLUSTER_COLORS[2]);
    expect(nextClusterColor([])).toBe(CLUSTER_COLORS[1]);
  });

  it("indexes each entity to its single cluster", () => {
    const index = clusterIndex([cluster("a", "A", ["e1", "e2"]), cluster("b", "B", ["e3"])]);

    expect(index.get("e2")?.id).toBe("a");
    expect(index.get("e3")?.id).toBe("b");
    expect(index.has("e4")).toBe(false);
  });

  it("adds members in order without duplicates and moves them out of other clusters", () => {
    const before = [cluster("a", "A", ["e1", "e2"]), cluster("b", "B", ["e3"]), cluster("c", "C", ["e9"])];
    const after = applyAddMembers(before, "b", ["e2", "e3", "e4"]);

    expect(after[0].entity_ids).toEqual(["e1"]);
    expect(after[1].entity_ids).toEqual(["e3", "e2", "e4"]);
    // Untouched clusters keep their identity (cheap React re-renders).
    expect(after[2]).toBe(before[2]);
  });

  it("removes members only from the target cluster; unknown ids are ignored", () => {
    const before = [cluster("a", "A", ["e1", "e2"]), cluster("b", "B", ["e1x"])];
    const after = applyRemoveMembers(before, "a", ["e2", "nope"]);

    expect(after[0].entity_ids).toEqual(["e1"]);
    expect(after[1]).toBe(before[1]);
    expect(applyRemoveMembers(before, "a", ["nope"])[0]).toBe(before[0]);
  });

  it("keeps only the members present in the loaded graph", () => {
    expect(liveMembers(cluster("a", "A", ["e1", "gone", "e2"]), (id) => id !== "gone")).toEqual(["e1", "e2"]);
  });
});
