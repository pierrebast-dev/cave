import { GitFork, Map as MapIcon, Network, GanttChart, type LucideIcon } from "lucide-react";
import type { CenterView } from "@/stores/graphStore";

/** The four main views, in header + shortcut order (keys 1–4). */
export interface ViewDef {
  id: Exclude<CenterView, "table">;
  label: string;
  icon: LucideIcon;
  shortcut: string;
}

export const VIEWS: ViewDef[] = [
  { id: "graph", label: "Graph", icon: Network, shortcut: "1" },
  { id: "map", label: "Map", icon: MapIcon, shortcut: "2" },
  { id: "timeline", label: "Timeline", icon: GanttChart, shortcut: "3" },
  { id: "tree", label: "Tree", icon: GitFork, shortcut: "4" },
];

/** Resolve a number key ("1".."4") to a view id, or null. */
export function viewForKey(key: string): ViewDef["id"] | null {
  return VIEWS.find((v) => v.shortcut === key)?.id ?? null;
}

/** "⌘" on Apple platforms, "Ctrl" elsewhere — for shortcut hints. */
export const MOD_KEY =
  typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform)
    ? "⌘"
    : "Ctrl";
