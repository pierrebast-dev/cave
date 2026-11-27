import { toast } from "sonner";

import { ApiError } from "../api/client";
import { useClusterStore } from "../stores/clusterStore";
import { useGraphStore } from "../stores/graphStore";
import { liveMembers } from "./clusters";

/** User-facing text for cluster API errors (409 duplicate name, 400 foreign entity). */
export function clusterErrorMessage(error: unknown): string {
  if (error instanceof ApiError && error.status === 409) return "A cluster with this name already exists.";
  if (error instanceof ApiError && error.status === 400) return "Some entities don't belong to this investigation.";
  return error instanceof Error ? error.message : String(error);
}

/** Open the "Group selection" dialog for the current graph selection (dock, ⌘K, context menu). */
export function groupSelection(extraIds: string[] = []): void {
  const selected = [...useGraphStore.getState().selectedNodeIds];
  const ids = [...new Set([...selected, ...extraIds])];
  if (ids.length === 0) {
    toast.info("Select entities to group first.");
    return;
  }
  useClusterStore.getState().openDialog({ kind: "create", entityIds: ids });
}

/** Add entities to an existing cluster (they leave their previous cluster). */
export async function addToCluster(clusterId: string, entityIds: string[]): Promise<void> {
  const { clusters, addMembers } = useClusterStore.getState();
  const cluster = clusters.find((c) => c.id === clusterId);
  try {
    await addMembers(clusterId, entityIds);
    const what = entityIds.length === 1 ? "1 entity" : `${entityIds.length} entities`;
    toast.success(`Added ${what} to ${cluster?.name ?? "cluster"}`);
  } catch (e) {
    toast.error(`Could not add to cluster: ${clusterErrorMessage(e)}`);
  }
}

/** Remove entities from a cluster. */
export async function removeFromCluster(clusterId: string, entityIds: string[]): Promise<void> {
  try {
    await useClusterStore.getState().removeMembers(clusterId, entityIds);
  } catch (e) {
    toast.error(`Could not remove from cluster: ${clusterErrorMessage(e)}`);
  }
}

/** Select the members of a cluster that are in the loaded graph. */
export function selectClusterMembers(clusterId: string): void {
  const cluster = useClusterStore.getState().clusters.find((c) => c.id === clusterId);
  if (!cluster) return;
  const { graph, selectNodes } = useGraphStore.getState();
  selectNodes(liveMembers(cluster, (id) => graph.hasNode(id)), "replace");
}
