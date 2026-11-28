import { Bot, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { EntityInspector } from "@/components/EntityInspector";
import { TransformPanel } from "@/components/TransformPanel";
import { AnalysisPanel } from "@/components/AnalysisPanel";
import { EventingPanel } from "@/components/EventingPanel";
import { InvestigatorPanel } from "@/components/investigator/InvestigatorPanel";
import { useUIStore } from "@/stores/uiStore";

function PanelHeader({ title, icon, onClose }: { title: string; icon?: React.ReactNode; onClose: () => void }) {
  return (
    <div className="flex h-10 shrink-0 items-center gap-2 border-b border-border px-4">
      {icon}
      <h2 className="flex-1 text-[13px] font-medium">{title}</h2>
      <Button
        variant="ghost"
        size="icon"
        className="size-7 text-muted-foreground"
        aria-label="Close panel"
        onClick={onClose}
      >
        <X className="size-4" />
      </Button>
    </div>
  );
}

/**
 * Right column: entity inspector (with transforms + analysis tabs) OR the agent
 * panel (plan → running → done step list, docs/STEP5-SPEC.md §4).
 */
export function RightPanel() {
  const rightMode = useUIStore((s) => s.rightMode);
  const setRightOpen = useUIStore((s) => s.setRightOpen);
  const close = () => setRightOpen(false);

  if (rightMode === "agent") {
    return (
      <aside className="flex h-full flex-col bg-sidebar" aria-label="Agent">
        <PanelHeader title="Agent" icon={<Bot className="size-4 text-muted-foreground" />} onClose={close} />
        <div className="min-h-0 flex-1">
          <InvestigatorPanel />
        </div>
      </aside>
    );
  }

  return (
    <aside className="flex h-full flex-col bg-sidebar" aria-label="Inspector">
      <Tabs defaultValue="details" className="flex h-full min-h-0 flex-col gap-0">
        <div className="flex h-10 shrink-0 items-center gap-2 border-b border-border pr-2 pl-3">
          <TabsList variant="line" className="h-10 flex-1 justify-start">
            <TabsTrigger value="details" className="text-[13px]">Details</TabsTrigger>
            <TabsTrigger value="transforms" className="text-[13px]">Transforms</TabsTrigger>
            <TabsTrigger value="analysis" className="text-[13px]">Analysis</TabsTrigger>
            <TabsTrigger value="activity" className="text-[13px]">Activity</TabsTrigger>
          </TabsList>
          <Button
            variant="ghost"
            size="icon"
            className="size-7 text-muted-foreground"
            aria-label="Close panel"
            onClick={close}
          >
            <X className="size-4" />
          </Button>
        </div>
        <TabsContent value="details" className="min-h-0 flex-1 overflow-hidden">
          <EntityInspector />
        </TabsContent>
        <TabsContent value="transforms" className="min-h-0 flex-1 overflow-hidden">
          <TransformPanel />
        </TabsContent>
        <TabsContent value="analysis" className="min-h-0 flex-1 overflow-hidden">
          <AnalysisPanel />
        </TabsContent>
        <TabsContent value="activity" className="min-h-0 flex-1 overflow-hidden">
          <EventingPanel />
        </TabsContent>
      </Tabs>
    </aside>
  );
}
