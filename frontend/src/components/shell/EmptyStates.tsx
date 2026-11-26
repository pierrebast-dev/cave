import { Bot, GanttChart, GitFork, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useUIStore } from "@/stores/uiStore";

/** Calm empty state: one sentence + one action (PLAN.md › Layout). */
export function EmptyState({
  icon: Icon,
  title,
  hint,
  action,
}: {
  icon: React.ComponentType<{ className?: string }>;
  title: string;
  hint?: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex h-full w-full flex-col items-center justify-center gap-3 p-8 text-center">
      <div className="flex size-12 items-center justify-center rounded-xl border border-border bg-card">
        <Icon className="size-5 text-muted-foreground" />
      </div>
      <div className="space-y-1">
        <p className="text-[15px] font-medium text-foreground">{title}</p>
        {hint && <p className="max-w-sm text-[13px] text-muted-foreground">{hint}</p>}
      </div>
      {action}
    </div>
  );
}

/** Shown on the graph when the investigation has no entities. */
export function GraphEmptyState() {
  const toggleRight = useUIStore((s) => s.toggleRight);
  const setLeftOpen = useUIStore((s) => s.setLeftOpen);
  return (
    <div className="pointer-events-none absolute inset-0 z-10">
      <EmptyState
        icon={Plus}
        title="No entities."
        hint="Add one from the sidebar, or let the agent start the investigation."
        action={
          <div className="pointer-events-auto flex gap-2">
            <Button variant="outline" size="sm" onClick={() => setLeftOpen(true)}>
              <Plus className="size-4" /> Add entity
            </Button>
            <Button size="sm" onClick={() => toggleRight("agent")}>
              <Bot className="size-4" /> Run agent
            </Button>
          </div>
        }
      />
    </div>
  );
}

/** Timeline view placeholder — the brush timeline lands in step 4. */
export function TimelineViewPlaceholder() {
  return (
    <EmptyState
      icon={GanttChart}
      title="Timeline"
      hint="The time-window view arrives in the next step."
    />
  );
}

/** Tree view placeholder — the genealogy layout lands in step 4. */
export function TreeViewPlaceholder() {
  return (
    <EmptyState
      icon={GitFork}
      title="Tree"
      hint="The family / organisation tree arrives in the next step."
    />
  );
}
