import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Cluster } from "../types/cluster";

const apiMock = vi.hoisted(() => ({
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  delete: vi.fn(),
  addMembers: vi.fn(),
  removeMembers: vi.fn(),
}));

vi.mock("../api/client", () => ({ api: { clusters: apiMock } }));

import { useClusterStore } from "./clusterStore";

function cluster(id: string, name: string, entityIds: string[] = [], extra: Partial<Cluster> = {}): Cluster {
  return {
    id,
    project_id: "p1",
    name,
    color: "#8E8E93",
    collapsed: false,
    entity_ids: entityIds,
    notes: "",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...extra,
  };
}

describe("clusterStore", () => {
  beforeEach(() => {
    Object.values(apiMock).forEach((fn) => fn.mockReset());
    useClusterStore.getState().reset();
  });

  it("loads the investigation's clusters", async () => {
    apiMock.list.mockResolvedValue([cluster("a", "A", ["e1"])]);

    await useClusterStore.getState().load("p1");

    expect(apiMock.list).toHaveBeenCalledWith("p1");
    expect(useClusterStore.getState()).toMatchObject({ projectId: "p1", loading: false, error: null });
    expect(useClusterStore.getState().clusters.map((c) => c.id)).toEqual(["a"]);
  });

  it("drops a late answer for a project that was closed meanwhile", async () => {
    let resolveFirst: (value: Cluster[]) => void = () => {};
    apiMock.list.mockReturnValueOnce(
      new Promise<Cluster[]>((resolve) => {
        resolveFirst = resolve;
      }),
    );
    const pending = useClusterStore.getState().load("p1");
    apiMock.list.mockResolvedValueOnce([]);
    await useClusterStore.getState().load("p2");

    resolveFirst([cluster("a", "A")]);
    await pending;

    expect(useClusterStore.getState().projectId).toBe("p2");
    expect(useClusterStore.getState().clusters).toEqual([]);
  });

  it("creates a cluster with a normalised colour and moves its members locally", async () => {
    apiMock.list.mockResolvedValueOnce([cluster("a", "A", ["e1", "e2"])]);
    await useClusterStore.getState().load("p1");
    const created = cluster("b", "B", ["e2"], { color: "#7FA7D9" });
    apiMock.create.mockResolvedValue(created);
    apiMock.list.mockResolvedValue([cluster("a", "A", ["e1"]), created]);

    await useClusterStore.getState().create("  B ", ["e2"], "#7fa7d9");

    expect(apiMock.create).toHaveBeenCalledWith("p1", { name: "B", color: "#7FA7D9", entity_ids: ["e2"] });
    const byId = Object.fromEntries(useClusterStore.getState().clusters.map((c) => [c.id, c.entity_ids]));
    expect(byId).toEqual({ a: ["e1"], b: ["e2"] });
  });

  it("patches optimistically and keeps the server answer", async () => {
    apiMock.list.mockResolvedValueOnce([cluster("a", "A")]);
    await useClusterStore.getState().load("p1");
    apiMock.update.mockResolvedValue(cluster("a", "A", [], { collapsed: true, updated_at: "later" }));

    const pending = useClusterStore.getState().setCollapsed("a", true);
    expect(useClusterStore.getState().clusters[0].collapsed).toBe(true);
    await pending;

    expect(apiMock.update).toHaveBeenCalledWith("p1", "a", { collapsed: true });
    expect(useClusterStore.getState().clusters[0].updated_at).toBe("later");
  });

  it("reverts an optimistic change when the API fails (e.g. 409 duplicate name)", async () => {
    apiMock.list.mockResolvedValueOnce([cluster("a", "A"), cluster("b", "B")]);
    await useClusterStore.getState().load("p1");
    apiMock.update.mockRejectedValue(new Error("409 duplicate"));

    await expect(useClusterStore.getState().rename("b", "A")).rejects.toThrow("409");

    expect(useClusterStore.getState().clusters.map((c) => c.name)).toEqual(["A", "B"]);
    expect(useClusterStore.getState().error).toContain("409");
  });

  it("adds members then re-reads the list (the backend moved them out of other clusters)", async () => {
    apiMock.list.mockResolvedValueOnce([cluster("a", "A", ["e1"]), cluster("b", "B")]);
    await useClusterStore.getState().load("p1");
    apiMock.addMembers.mockResolvedValue(cluster("b", "B", ["e1"]));
    apiMock.list.mockResolvedValueOnce([cluster("a", "A"), cluster("b", "B", ["e1"])]);

    await useClusterStore.getState().addMembers("b", ["e1"]);

    expect(apiMock.addMembers).toHaveBeenCalledWith("p1", "b", ["e1"]);
    expect(apiMock.list).toHaveBeenCalledTimes(2);
    expect(useClusterStore.getState().clusters.map((c) => c.entity_ids)).toEqual([[], ["e1"]]);
  });

  it("re-reads the list after replacing entity_ids with PATCH", async () => {
    apiMock.list.mockResolvedValueOnce([cluster("a", "A", ["e1"]), cluster("b", "B")]);
    await useClusterStore.getState().load("p1");
    apiMock.update.mockResolvedValue(cluster("b", "B", ["e1"]));
    apiMock.list.mockResolvedValueOnce([cluster("a", "A"), cluster("b", "B", ["e1"])]);

    await useClusterStore.getState().update("b", { entity_ids: ["e1"] });

    expect(apiMock.list).toHaveBeenCalledTimes(2);
    expect(useClusterStore.getState().clusters[0].entity_ids).toEqual([]);
  });

  it("removes members and deletes clusters", async () => {
    apiMock.list.mockResolvedValueOnce([cluster("a", "A", ["e1", "e2"])]);
    await useClusterStore.getState().load("p1");
    apiMock.removeMembers.mockResolvedValue(cluster("a", "A", ["e1"]));
    apiMock.delete.mockResolvedValue(undefined);

    await useClusterStore.getState().removeMembers("a", ["e2"]);
    expect(apiMock.removeMembers).toHaveBeenCalledWith("p1", "a", ["e2"]);
    expect(useClusterStore.getState().clusters[0].entity_ids).toEqual(["e1"]);

    await useClusterStore.getState().remove("a");
    expect(apiMock.delete).toHaveBeenCalledWith("p1", "a");
    expect(useClusterStore.getState().clusters).toEqual([]);
  });

  it("opens and closes dialogs", () => {
    useClusterStore.getState().openDialog({ kind: "create", entityIds: ["e1"] });
    expect(useClusterStore.getState().dialog).toEqual({ kind: "create", entityIds: ["e1"] });
    useClusterStore.getState().closeDialog();
    expect(useClusterStore.getState().dialog).toBeNull();
  });
});
