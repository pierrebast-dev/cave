import { describe, expect, it } from "vitest";

import { ENTITY_TYPE_META } from "../types/entity";
import {
  BASE_EDGE_COLOR,
  CONFIDENCE_COLORS,
  EDGE_WIDTH,
  NODE_BORDER,
  NODE_BORDER_WIDTH,
  NODE_FILL,
  NODE_HOVER_BORDER,
  NODE_SELECTED_BORDER,
  NODE_SELECTED_BORDER_WIDTH,
  STRONG_EDGE_WIDTH,
  contrastOnLight,
  edgeStyle,
  hexToRgba,
  isEdgeLabelVisible,
  nodeRingStyle,
  withAlpha,
  getGraphPalette,
  themedEdgeColor,
  themedEntityColor,
} from "./graphTheme";

describe("graphTheme", () => {
  it("keeps the stored edge colour in the dark theme", () => {
    const dark = getGraphPalette("dark");

    expect(themedEdgeColor(BASE_EDGE_COLOR, dark)).toBe(BASE_EDGE_COLOR);
  });

  it("swaps the stored edge colour for the light theme's", () => {
    const light = getGraphPalette("light");

    expect(themedEdgeColor(BASE_EDGE_COLOR, light)).toBe(light.edge);
    expect(themedEdgeColor(undefined, light)).toBe(light.edge);
    expect(light.edge).not.toBe(BASE_EDGE_COLOR);
  });

  it("leaves edges with their own colour alone", () => {
    expect(themedEdgeColor("#ff0000", getGraphPalette("light"))).toBe("#ff0000");
  });

  it("uses dark label text on the light canvas", () => {
    expect(getGraphPalette("light").label).not.toBe(getGraphPalette("dark").label);
  });
});

describe("themedEntityColor", () => {
  const typeColors = Object.values(ENTITY_TYPE_META).map((meta) => meta.color);

  it("leaves every colour alone in the dark theme", () => {
    typeColors.forEach((color) => expect(themedEntityColor(color, "dark")).toBe(color));
  });

  it("gives every built-in type colour at least 3:1 on the light background", () => {
    typeColors.forEach((color) => {
      expect(contrastOnLight(themedEntityColor(color, "light"))).toBeGreaterThanOrEqual(3);
    });
  });

  it("darkens pale colours only as far as needed", () => {
    const documentColor = themedEntityColor("#e2e8f0", "light");

    expect(documentColor).toMatch(/^#[0-9a-f]{6}$/);
    expect(contrastOnLight(documentColor)).toBeLessThan(3.2);
  });

  it("keeps colours that already contrast enough, and unknown formats", () => {
    expect(themedEntityColor("#6366f1", "light")).toBe("#6366f1");
    expect(themedEntityColor("rgb(1, 2, 3)", "light")).toBe("rgb(1, 2, 3)");
  });
});

describe("step 4 graph look", () => {
  it("uses the monochrome disc tokens from the spec", () => {
    expect(NODE_FILL).toBe("#1F1F22");
    expect(NODE_BORDER).toBe("#3A3A3C");
    expect(BASE_EDGE_COLOR).toBe("#48484A");
    expect(NODE_BORDER_WIDTH).toBe(1.5);
  });

  it("rings a node in its confidence colour, grey without one", () => {
    expect(nodeRingStyle({ confidence: "confirmed" }).borderColor).toBe(CONFIDENCE_COLORS.confirmed);
    expect(nodeRingStyle({ confidence: "plausible" }).borderColor).toBe(CONFIDENCE_COLORS.plausible);
    expect(nodeRingStyle({}).borderColor).toBe(NODE_BORDER);
    expect(nodeRingStyle({ confidence: "speculative" }).dashed).toBe(1);
    expect(nodeRingStyle({ confidence: "probable" }).dashed).toBe(0);
  });

  it("gives a selected node a thick white ring, whatever its confidence", () => {
    const ring = nodeRingStyle({ confidence: "probable", selected: true, hovered: true });

    expect(ring).toEqual({ borderColor: NODE_SELECTED_BORDER, borderSize: NODE_SELECTED_BORDER_WIDTH, dashed: 0 });
    expect(NODE_SELECTED_BORDER_WIDTH).toBeGreaterThan(NODE_BORDER_WIDTH);
    expect(nodeRingStyle({ hovered: true }).borderColor).toBe(NODE_HOVER_BORDER);
  });

  it("draws thin grey edges, lighter when speculative and thicker when strong", () => {
    expect(edgeStyle({})).toEqual({ color: BASE_EDGE_COLOR, size: EDGE_WIDTH });
    expect(edgeStyle({ confidence: "speculative" }).color).toBe(`${BASE_EDGE_COLOR}80`);
    expect(edgeStyle({ strong: true }).size).toBe(STRONG_EDGE_WIDTH);
    expect(edgeStyle({ strong: true }).size).toBeGreaterThan(edgeStyle({}).size);
    expect(edgeStyle({ selected: true }).color).toBe(NODE_SELECTED_BORDER);
  });

  it("shows edge labels only for the hovered edge or edges of the hovered/selected node", () => {
    const edge = { edgeId: "e1", source: "a", target: "b" };

    expect(isEdgeLabelVisible(edge)).toBe(false);
    expect(isEdgeLabelVisible({ ...edge, hoveredEdgeId: "e1" })).toBe(true);
    expect(isEdgeLabelVisible({ ...edge, hoveredEdgeId: "e2" })).toBe(false);
    expect(isEdgeLabelVisible({ ...edge, selectedEdgeId: "e1" })).toBe(true);
    expect(isEdgeLabelVisible({ ...edge, hoveredNodeId: "b" })).toBe(true);
    expect(isEdgeLabelVisible({ ...edge, hoveredNodeId: "c" })).toBe(false);
    expect(isEdgeLabelVisible({ ...edge, selectedNodeIds: new Set(["a"]) })).toBe(true);
    expect(isEdgeLabelVisible({ ...edge, selectedNodeIds: new Set(["z"]) })).toBe(false);
  });

  it("converts colours for canvas halos", () => {
    expect(withAlpha("#7FA7D9", 0x1a)).toBe("#7FA7D91a");
    expect(withAlpha("rgb(1,2,3)", 10)).toBe("rgb(1,2,3)");
    expect(hexToRgba("#FF8000", 0.1)).toBe("rgba(255, 128, 0, 0.1)");
  });
});
