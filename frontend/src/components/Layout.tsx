import { lazy, Suspense } from "react";
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable";
import { TooltipProvider } from "@/components/ui/tooltip";
import { GraphCanvas } from "./GraphCanvas";
import { GraphDock } from "./GraphDock";
import { ContextMenu } from "./ContextMenu";
import { CreateConnectionDialog } from "./CreateConnectionDialog";
import { SearchBar } from "./SearchBar";
import { TableView } from "./TableView";
import { TimelinePanel } from "./TimelinePanel";
import { AppHeader } from "./shell/AppHeader";
import { LeftSidebar } from "./shell/LeftSidebar";
import { RightPanel } from "./shell/RightPanel";
import { CommandPalette } from "./shell/CommandPalette";
import { GlobalDialogs } from "./shell/GlobalDialogs";
import { GraphEmptyState, TreeViewPlaceholder } from "./shell/EmptyStates";
import { useKeyboardShortcuts } from "../hooks/useKeyboardShortcuts";
import { useGraphStore } from "../stores/graphStore";
import { useUIStore } from "../stores/uiStore";

// MapLibre is heavy: load it only when the map view is opened.
const MapView = lazy(() => import("./MapView").then((m) => ({ default: m.MapView })));

/** Graph canvas + its floating dock + in-graph find (Ctrl+F). */
function GraphStage() {
  const isEmpty = useGraphStore((s) => s.entities.size === 0 && !s.loading);
  return (
    <div className="relative h-full w-full">
      <GraphCanvas />
      {isEmpty && <GraphEmptyState />}
      <SearchBar />
      <GraphDock />
    </div>
  );
}

/** The active center view. Keys 1–4 / header toggle switch it. */
function CenterStage() {
  const centerView = useGraphStore((s) => s.centerView);

  switch (centerView) {
    case "map":
      return (
        <Suspense fallback={<div className="h-full w-full bg-background" />}>
          <MapView />
        </Suspense>
      );
    case "timeline":
      // Step 3: the existing OGI bucket timeline above a time-filtered graph.
      // Step 4 replaces the strip with a brush.
      return (
        <div className="flex h-full flex-col">
          <div className="h-[250px] shrink-0 border-b border-border bg-card">
            <TimelinePanel />
          </div>
          <div className="min-h-0 flex-1">
            <GraphStage />
          </div>
        </div>
      );
    case "tree":
      return <TreeViewPlaceholder />;
    case "table":
      return <TableView />;
    default:
      return <GraphStage />;
  }
}

/**
 * App shell: thin header, then three resizable columns
 * (sidebar · active view · inspector/agent). Side columns collapse.
 */
export function Layout() {
  useKeyboardShortcuts();
  const leftOpen = useUIStore((s) => s.leftOpen);
  const rightOpen = useUIStore((s) => s.rightOpen);

  return (
    <TooltipProvider delayDuration={400}>
      <div className="flex h-screen w-screen flex-col overflow-hidden bg-background text-foreground">
        <AppHeader />
        <ResizablePanelGroup orientation="horizontal" className="min-h-0 flex-1">
          {leftOpen && (
            <>
              <ResizablePanel id="left" defaultSize="248px" minSize="200px" maxSize="400px">
                <LeftSidebar />
              </ResizablePanel>
              <ResizableHandle />
            </>
          )}
          <ResizablePanel id="center" minSize="30%">
            <main className="relative h-full w-full overflow-hidden" aria-label="View">
              <CenterStage />
            </main>
          </ResizablePanel>
          {rightOpen && (
            <>
              <ResizableHandle />
              <ResizablePanel id="right" defaultSize="340px" minSize="280px" maxSize="560px">
                <RightPanel />
              </ResizablePanel>
            </>
          )}
        </ResizablePanelGroup>

        <CommandPalette />
        <GlobalDialogs />
        <ContextMenu />
        <CreateConnectionDialog />
      </div>
    </TooltipProvider>
  );
}
