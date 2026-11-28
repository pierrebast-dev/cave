import type { Confidence } from "../types/entity";

/** Only the dark theme is used by the app; the light palette is kept for future theming. */
export type ResolvedTheme = "dark" | "light";

/** The app is dark-only for now. */
export const APP_THEME: ResolvedTheme = "dark";

/**
 * Colour stored on graph edges. Sigma draws on a canvas, so CSS theme tokens do not
 * reach it; renderers swap this value for the active theme's edge colour instead.
 */
export const BASE_EDGE_COLOR = "#48484A";

export interface LabelStyle {
  color: string;
  background: string;
}

export interface GraphPalette {
  theme: ResolvedTheme;
  label: string;
  edge: string;
  selectedEdge: string;
  hoveredEdge: string;
  selectedLabel: LabelStyle;
  pinnedLabel: LabelStyle;
  connectionLabel: LabelStyle;
  /** Ring drawn around person photos in exported images. */
  imageRing: string;
}

const DARK_PALETTE: GraphPalette = {
  theme: "dark",
  label: "#E5E5EA",
  edge: BASE_EDGE_COLOR,
  selectedEdge: "#F5F5F7",
  hoveredEdge: "#8E8E93",
  selectedLabel: { color: "#0A0A0B", background: "#F5F5F7" },
  pinnedLabel: { color: "#F5F5F7", background: "#2C2C2E" },
  connectionLabel: { color: "#0A0A0B", background: "#F2C46D" },
  imageRing: "rgba(255,255,255,0.2)",
};

const LIGHT_PALETTE: GraphPalette = {
  theme: "light",
  label: "#1f2937",
  edge: "#8a90a2",
  selectedEdge: "#2563eb",
  hoveredEdge: "#60a5fa",
  selectedLabel: { color: "#f9fafb", background: "#1f2937" },
  pinnedLabel: { color: "#1e3a8a", background: "#dbeafe" },
  connectionLabel: { color: "#78350f", background: "#fde68a" },
  imageRing: "rgba(15,23,42,0.2)",
};

export function getGraphPalette(theme: ResolvedTheme): GraphPalette {
  return theme === "light" ? LIGHT_PALETTE : DARK_PALETTE;
}

/** The colour to draw an edge with: the theme's edge colour unless the edge has its own. */
export function themedEdgeColor(color: string | undefined, palette: GraphPalette): string {
  return !color || color === BASE_EDGE_COLOR ? palette.edge : color;
}

type Rgb = [number, number, number];

/** The light theme's background (--color-bg), which the graph canvas also uses. */
const LIGHT_BACKGROUND: Rgb = [0xf5, 0xf6, 0xfa];
/** WCAG 1.4.11 minimum contrast for icons and other graphics. */
const GRAPHIC_CONTRAST = 3;

function parseHexColor(color: string): Rgb | null {
  const match = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(color.trim());
  if (!match) return null;
  const hex = match[1].length === 3 ? [...match[1]].map((digit) => digit + digit).join("") : match[1];
  return [0, 2, 4].map((start) => Number.parseInt(hex.slice(start, start + 2), 16)) as Rgb;
}

function relativeLuminance(rgb: Rgb): number {
  const [r, g, b] = rgb.map((value) => {
    const channel = value / 255;
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrastRatio(a: Rgb, b: Rgb): number {
  const [lighter, darker] = [relativeLuminance(a), relativeLuminance(b)].sort((x, y) => y - x);
  return (lighter + 0.05) / (darker + 0.05);
}

/** Contrast of a hex colour against the light background, or null for other colour formats. */
export function contrastOnLight(color: string): number | null {
  const rgb = parseHexColor(color);
  return rgb ? contrastRatio(rgb, LIGHT_BACKGROUND) : null;
}

function shade(rgb: Rgb, amount: number): Rgb {
  return rgb.map((value) => Math.round(value * (1 - amount))) as Rgb;
}

function readableOnLight(color: string): string {
  const rgb = parseHexColor(color);
  if (!rgb || contrastRatio(rgb, LIGHT_BACKGROUND) >= GRAPHIC_CONTRAST) return color;
  // Find the least shading towards black that reaches the target, so the hue is kept.
  let low = 0;
  let high = 1;
  for (let step = 0; step < 12; step++) {
    const middle = (low + high) / 2;
    if (contrastRatio(shade(rgb, middle), LIGHT_BACKGROUND) >= GRAPHIC_CONTRAST) high = middle;
    else low = middle;
  }
  return `#${shade(rgb, high).map((value) => value.toString(16).padStart(2, "0")).join("")}`;
}

const lightEntityColors = new Map<string, string>();

/**
 * The colour to draw an entity type's icon or node with. Type colours are picked for the dark
 * theme and many are pale 300/400 shades that all but vanish on a light background, so in the
 * light theme a colour under 3:1 is darkened just enough to reach it. Other colours, and every
 * colour in the dark theme, are returned unchanged.
 */
export function themedEntityColor(color: string, theme: ResolvedTheme): string {
  if (theme === "dark") return color;
  let themed = lightEntityColors.get(color);
  if (themed === undefined) {
    themed = readableOnLight(color);
    lightEntityColors.set(color, themed);
  }
  return themed;
}

/* ── Step 4 graph look (docs/STEP4-SPEC.md §3) ──────────────────────────── */


/** Node disc fill: entity-type colours are no longer used (colour = meaning only). */
export const NODE_FILL = "#1F1F22";
/** Default node ring, used when an entity has no confidence. */
export const NODE_BORDER = "#3A3A3C";
/** Monochrome node icon. */
export const NODE_ICON = "#F5F5F7";
export const NODE_HOVER_BORDER = "#8E8E93";
export const NODE_SELECTED_BORDER = "#F5F5F7";
/** Ring widths in screen pixels. */
export const NODE_BORDER_WIDTH = 1.5;
export const NODE_SELECTED_BORDER_WIDTH = 3;
export const CLUSTER_BORDER_WIDTH = 2.5;

export const EDGE_WIDTH = 1;
export const STRONG_EDGE_WIDTH = 3.5;
export const EDGE_LABEL_COLOR = "#8E8E93";

/** Mirrors --confidence-* in styles/globals.css (canvas can't read CSS variables cheaply). */
export const CONFIDENCE_COLORS: Record<Confidence, string> = {
  confirmed: "#7FD49A",
  probable: "#8AB4F8",
  plausible: "#F2C46D",
  speculative: "#8E8E93",
};

export const CONFIDENCE_LABELS: Record<Confidence, string> = {
  confirmed: "Confirmed",
  probable: "Probable",
  plausible: "Plausible",
  speculative: "Speculative",
};

export interface NodeRingStyle {
  borderColor: string;
  borderSize: number;
  /** 1 = dashed ring (speculative), 0 = solid. */
  dashed: number;
}

/** Ring of an entity node: confidence colour, white when selected, grey on hover. */
export function nodeRingStyle(options: {
  confidence?: Confidence | null;
  selected?: boolean;
  hovered?: boolean;
}): NodeRingStyle {
  const { confidence, selected = false, hovered = false } = options;
  const dashed = confidence === "speculative" ? 1 : 0;
  if (selected) return { borderColor: NODE_SELECTED_BORDER, borderSize: NODE_SELECTED_BORDER_WIDTH, dashed: 0 };
  if (hovered) return { borderColor: NODE_HOVER_BORDER, borderSize: NODE_BORDER_WIDTH, dashed };
  const borderColor = confidence ? CONFIDENCE_COLORS[confidence] ?? NODE_BORDER : NODE_BORDER;
  return { borderColor, borderSize: NODE_BORDER_WIDTH, dashed };
}

export interface EdgeStyle {
  color: string;
  size: number;
}

/**
 * Edge line: thin mid grey; speculative edges lighter (Sigma 3 has no dashed edge
 * program); `strong` (step 6 entity resolution) thicker; hover/selection brighter.
 */
export function edgeStyle(options: {
  confidence?: Confidence | null;
  strong?: boolean;
  hovered?: boolean;
  selected?: boolean;
}): EdgeStyle {
  const { confidence, strong = false, hovered = false, selected = false } = options;
  const base = strong ? STRONG_EDGE_WIDTH : EDGE_WIDTH;
  if (selected) return { color: NODE_SELECTED_BORDER, size: base + 1 };
  if (hovered) return { color: NODE_HOVER_BORDER, size: base + 1 };
  if (confidence === "speculative") return { color: withAlpha(BASE_EDGE_COLOR, 0x80), size: base };
  return { color: BASE_EDGE_COLOR, size: base };
}

/** Edge labels are shown on hover only: the edge itself, or an edge of the hovered/selected node. */
export function isEdgeLabelVisible(options: {
  edgeId: string;
  source: string;
  target: string;
  hoveredEdgeId?: string | null;
  selectedEdgeId?: string | null;
  hoveredNodeId?: string | null;
  selectedNodeIds?: ReadonlySet<string>;
}): boolean {
  const { edgeId, source, target, hoveredEdgeId, selectedEdgeId, hoveredNodeId, selectedNodeIds } = options;
  if (edgeId === hoveredEdgeId || edgeId === selectedEdgeId) return true;
  if (hoveredNodeId && (source === hoveredNodeId || target === hoveredNodeId)) return true;
  return Boolean(selectedNodeIds && (selectedNodeIds.has(source) || selectedNodeIds.has(target)));
}

/** `#RRGGBB` + alpha byte → `#RRGGBBAA`; other formats are returned unchanged. */
export function withAlpha(color: string, alpha: number): string {
  if (!/^#[0-9a-f]{6}$/i.test(color)) return color;
  const byte = Math.max(0, Math.min(255, Math.round(alpha)));
  return `${color}${byte.toString(16).padStart(2, "0")}`;
}

/** `#RRGGBB` → `rgba(r, g, b, a)` for 2D canvas fills (cluster halos). */
export function hexToRgba(color: string, alpha: number): string {
  const rgb = parseHexColor(color);
  if (!rgb) return color;
  return `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, ${alpha})`;
}
