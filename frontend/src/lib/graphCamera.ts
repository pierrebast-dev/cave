import type Sigma from "sigma";

/** Room kept free at the bottom of the canvas for the floating dock. */
export const DOCK_PADDING_BOTTOM = 80;
/** Node labels are drawn to the right of the disc: keep room for them on that side. */
export const LABEL_PADDING_RIGHT = 96;

/**
 * Fit the whole graph in the canvas minus the dock strip at the bottom
 * (docs/STEP4-SPEC.md §3: "Fit to view leaves room for the bottom dock").
 * Sigma's `animatedReset` centres on the full viewport; this zooms out just enough
 * for the graph to fit in `height - paddingBottom` × `width - paddingRight` and moves it
 * up/left by half the paddings.
 */
export function fitGraphToView(
  sigma: Sigma | null | undefined,
  options: { duration?: number; paddingBottom?: number; paddingRight?: number } = {},
): void {
  if (!sigma) return;
  const { duration = 300, paddingBottom = DOCK_PADDING_BOTTOM, paddingRight = LABEL_PADDING_RIGHT } = options;
  const camera = sigma.getCamera();
  const { width, height } = sigma.getDimensions();
  if (!width || !height || height <= paddingBottom * 2) {
    if (duration > 0) void camera.animatedReset({ duration });
    else camera.setState({ x: 0.5, y: 0.5, ratio: 1, angle: 0 });
    return;
  }
  const right = width > paddingRight * 3 ? paddingRight : 0;
  const ratio = Math.max(height / (height - paddingBottom), width / (width - right));
  const target = sigma.viewportToFramedGraph(
    { x: width / 2 + right / 2, y: height / 2 + paddingBottom / 2 },
    { cameraState: { x: 0.5, y: 0.5, ratio, angle: 0 } },
  );
  const state = { x: target.x, y: target.y, ratio, angle: 0 };
  if (duration > 0) void camera.animate(state, { duration });
  else camera.setState(state);
}

/**
 * Centre the camera on one node, zooming in a little (never out). No-op when the
 * node is not rendered (e.g. hidden by a filter).
 */
export function centerCameraOnNode(sigma: Sigma | null | undefined, nodeId: string, duration = 300): boolean {
  const data = sigma?.getNodeDisplayData(nodeId);
  if (!sigma || !data) return false;
  const camera = sigma.getCamera();
  const state = { x: data.x, y: data.y, ratio: Math.min(camera.getState().ratio, 0.8) };
  if (duration > 0) void camera.animate(state, { duration });
  else camera.setState(state);
  return true;
}
