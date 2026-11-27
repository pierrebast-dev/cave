import type { RasterSourceSpecification } from "maplibre-gl";

import type { ResolvedTheme } from "./graphTheme";

export type Basemap = "darkMatter" | "darkGray" | "light" | "lightDetail" | "sat";

/** CARTO Dark Matter vector style: public, no API key; its sources carry the OSM + CARTO attribution. */
export const DARK_MATTER_STYLE_URL = "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json";

/**
 * A basemap is either the vector style the map is created with (`style`), or a raster
 * layer drawn over it (`raster`). Switching basemaps only toggles raster layer
 * visibility, so the data layers added on top survive (no `setStyle`).
 */
export type BasemapOption =
  | { id: Basemap; label: string; kind: "style"; styleUrl: string }
  | { id: Basemap; label: string; kind: "raster"; source: RasterSourceSpecification };

function rasterSource(tiles: string[], attribution: string): RasterSourceSpecification {
  return { type: "raster", tiles, tileSize: 256, attribution };
}

/** The selectable basemaps, default (CARTO Dark Matter) first. None needs a key. */
export function getBasemapOptions(): BasemapOption[] {
  return [
    { id: "darkMatter", label: "CARTO Dark Matter", kind: "style", styleUrl: DARK_MATTER_STYLE_URL },
    {
      id: "darkGray",
      label: "Esri Dark Gray",
      kind: "raster",
      source: rasterSource(
        ["https://services.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}"],
        "Tiles &copy; Esri",
      ),
    },
    {
      id: "light",
      label: "OSM Standard",
      kind: "raster",
      source: rasterSource(
        ["https://a.tile.openstreetmap.org/{z}/{x}/{y}.png", "https://b.tile.openstreetmap.org/{z}/{x}/{y}.png"],
        "&copy; OpenStreetMap Contributors",
      ),
    },
    {
      id: "lightDetail",
      label: "OSM Humanitarian",
      kind: "raster",
      source: rasterSource(
        ["https://a.tile.openstreetmap.fr/hot/{z}/{x}/{y}.png"],
        "&copy; OpenStreetMap Contributors, Humanitarian OpenStreetMap Team",
      ),
    },
    {
      id: "sat",
      label: "Satellite (Esri)",
      kind: "raster",
      source: rasterSource(
        ["https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"],
        "Tiles &copy; Esri",
      ),
    },
  ];
}

const PREFERRED_BASEMAPS: Record<ResolvedTheme, Basemap[]> = {
  dark: ["darkMatter", "darkGray"],
  light: ["light"],
};

/** The basemap the map opens on for a theme, out of the ones on offer. */
export function defaultBasemap(options: BasemapOption[], theme: ResolvedTheme): Basemap {
  const available = new Set(options.map((option) => option.id));
  return PREFERRED_BASEMAPS[theme].find((id) => available.has(id)) ?? options[0].id;
}

/** The vector style the map is created with (the first `style` option). */
export function baseStyleUrl(options: BasemapOption[]): string {
  const style = options.find((option) => option.kind === "style");
  return style && style.kind === "style" ? style.styleUrl : DARK_MATTER_STYLE_URL;
}

export function basemapLayerId(id: Basemap): string {
  return `basemap-${id}`;
}
