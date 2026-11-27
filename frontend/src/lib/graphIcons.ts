import dynamicIconImports from "lucide-react/dynamicIconImports";

import { isCustomSvgIcon, resolveEntityIconName } from "./entityIconRegistry";
import { NODE_ICON } from "./graphTheme";

/**
 * Monochrome node icons for the Sigma canvas. Lucide icon data is turned into an SVG
 * image (stroke `#F5F5F7`, 1.5) once per icon name and cached; the two custom SVG icons
 * in /public/icons are recoloured the same way. Images load asynchronously, so callers
 * pass `onReady` to schedule a re-render.
 */

type IconNode = [string, Record<string, string | number>][];
type CacheEntry = HTMLImageElement | "loading" | "missing";

const cache = new Map<string, CacheEntry>();
const waiting = new Set<() => void>();

function escapeAttr(value: string | number): string {
  return String(value).replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
}

/** SVG markup for Lucide icon data (exported for tests). */
export function lucideNodeToSvg(node: IconNode, color = NODE_ICON, strokeWidth = 1.75): string {
  const children = node
    .map(([tag, attrs]) => {
      const attributes = Object.entries(attrs)
        .filter(([key]) => key !== "key")
        .map(([key, value]) => `${key}="${escapeAttr(value)}"`)
        .join(" ");
      return `<${tag} ${attributes}/>`;
    })
    .join("");
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" viewBox="0 0 24 24" fill="none" ` +
    `stroke="${color}" stroke-width="${strokeWidth}" stroke-linecap="round" stroke-linejoin="round">${children}</svg>`
  );
}

/** Recolour a black-stroked custom SVG (public/icons/*.svg). */
export function recolorSvg(svg: string, color = NODE_ICON): string {
  return svg.replace(/(stroke|fill)="(black|#000|#000000)"/gi, `$1="${color}"`);
}

function toImage(svg: string, key: string) {
  const image = new Image();
  image.decoding = "async";
  image.onload = () => {
    cache.set(key, image);
    const callbacks = [...waiting];
    waiting.clear();
    callbacks.forEach((cb) => cb());
  };
  image.onerror = () => cache.set(key, "missing");
  image.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

function load(name: string) {
  cache.set(name, "loading");
  if (isCustomSvgIcon(name)) {
    fetch(`/icons/${name}.svg`)
      .then((res) => (res.ok ? res.text() : Promise.reject(new Error(String(res.status)))))
      .then((svg) => toImage(recolorSvg(svg), name))
      .catch(() => cache.set(name, "missing"));
    return;
  }
  const importer = dynamicIconImports[name as keyof typeof dynamicIconImports];
  if (!importer) {
    cache.set(name, "missing");
    return;
  }
  importer()
    .then((module) => {
      const data = (module as unknown as { __iconData?: { node?: IconNode } }).__iconData;
      if (!data?.node) throw new Error("no icon data");
      toImage(lucideNodeToSvg(data.node), name);
    })
    .catch(() => cache.set(name, "missing"));
}

/** The icon image if loaded; starts loading it otherwise and calls `onReady` once any icon loads. */
export function getNodeIcon(iconName: string, onReady?: () => void): HTMLImageElement | null {
  const name = resolveEntityIconName(iconName || "hash");
  const entry = cache.get(name);
  if (entry instanceof HTMLImageElement) return entry;
  if (entry === "missing") return name === "hash" ? null : getNodeIcon("hash", onReady);
  if (onReady) waiting.add(onReady);
  if (entry === undefined) load(name);
  return null;
}
