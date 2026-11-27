import { GraphCanvas } from "../GraphCanvas";
import { GraphDock } from "../GraphDock";
import { SearchBar } from "../SearchBar";
import { GraphEmptyState } from "../shell/EmptyStates";
import { useGraphStore } from "../../stores/graphStore";

/** Graph canvas + its floating dock + in-graph find (Ctrl+F). */
export function GraphStage({ emptyState = true }: { emptyState?: boolean }) {
  const isEmpty = useGraphStore((s) => s.entities.size === 0 && !s.loading);
  return (
    <div className="relative h-full w-full">
      <GraphCanvas />
      {emptyState && isEmpty && <GraphEmptyState />}
      <SearchBar />
      <GraphDock />
    </div>
  );
}
