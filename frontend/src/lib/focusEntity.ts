import { centerCameraOnNode } from "@/lib/graphCamera";
import { useGraphStore } from "@/stores/graphStore";
import { getSigmaRef } from "@/stores/sigmaRef";

/**
 * Show an entity discovered by the agent: switch to the graph view, select it,
 * and centre the Sigma camera on it.
 *
 * The run may have created the entity after the graph was loaded, so the graph is
 * reloaded first when the node is missing. When the graph view was not mounted the
 * Sigma instance needs a frame or two to render: retry for ~1s.
 */
export async function focusDiscoveredEntity(projectId: string, entityId: string): Promise<boolean> {
  const graph = useGraphStore.getState();
  if (!graph.entities.has(entityId)) {
    await graph.loadGraph(projectId);
  }
  const state = useGraphStore.getState();
  if (!state.entities.has(entityId)) return false;
  state.setCenterView("graph");
  state.selectNodes([entityId]);

  for (let attempt = 0; attempt < 20; attempt += 1) {
    if (centerCameraOnNode(getSigmaRef(), entityId)) return true;
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  return true; // selected, even if the camera could not move (node hidden by a filter)
}
