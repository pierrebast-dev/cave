import { Ban, Check, Circle, CircleAlert, Hand, Loader2 } from "lucide-react";
import { cn } from "cn";
import { Button } from "@/components/ui/button";
import type { AgentPlanItem, PlanItemStatus } from "@/types/agent";

const STATUS_LABEL: Record<PlanItemStatus, string> = {
  pending: "Pending",
  running: "Running",
  waiting_approval: "Needs approval",
  done: "Done",
  failed: "Failed",
  skipped: "Skipped",
};

function StatusIcon({ status }: { status: PlanItemStatus }) {
  const common = "size-4 shrink-0";
  switch (status) {
    case "running":
      return <Loader2 className={cn(common, "animate-spin text-foreground motion-reduce:animate-none")} strokeWidth={1.5} />;
    case "waiting_approval":
      return <Hand className={cn(common, "text-confidence-plausible")} strokeWidth={1.5} />;
    case "done":
      return <Check className={cn(common, "text-confidence-confirmed")} strokeWidth={2} />;
    case "failed":
      return <CircleAlert className={cn(common, "text-destructive")} strokeWidth={1.5} />;
    case "skipped":
      return <Ban className={cn(common, "text-muted-foreground")} strokeWidth={1.5} />;
    default:
      return <Circle className={cn(common, "text-muted-foreground")} strokeWidth={1.5} />;
  }
}

function itemTarget(item: AgentPlanItem): string | null {
  if (item.tool_name === "run_transform") {
    return [item.transform_name, item.entity_value].filter(Boolean).join(" · ") || null;
  }
  const type = typeof item.tool_params.type === "string" ? item.tool_params.type : null;
  return ["create", type, item.entity_value].filter(Boolean).join(" · ");
}

interface PlanListProps {
  items: AgentPlanItem[];
  disabled?: boolean;
  onApprove: (item: AgentPlanItem, approveAll: boolean) => void;
  onReject: (item: AgentPlanItem) => void;
}

/** Ordered plan items with a status icon + text label, approval prompt inline. */
export function PlanList({ items, disabled = false, onApprove, onReject }: PlanListProps) {
  return (
    <ol className="space-y-1" aria-label="Plan">
      {items.map((item) => {
        const target = itemTarget(item);
        const waiting = item.status === "waiting_approval";
        return (
          <li
            key={item.id}
            className={cn(
              "rounded-lg border border-transparent px-2 py-2",
              item.status === "running" && "border-border bg-card",
              waiting && "border-confidence-plausible/70 bg-card",
            )}
          >
            <div className="flex items-start gap-2.5">
              <span className="mt-0.5" aria-hidden>
                <StatusIcon status={item.status} />
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex items-baseline justify-between gap-2">
                  <p
                    className={cn(
                      "min-w-0 text-[13px] leading-5",
                      item.status === "skipped" ? "text-muted-foreground line-through decoration-border" : "text-foreground",
                    )}
                  >
                    <span className="mr-1.5 text-muted-foreground tabular-nums">{item.index + 1}.</span>
                    {item.title}
                  </p>
                  <span
                    className={cn(
                      "shrink-0 text-[11px]",
                      waiting ? "font-medium text-confidence-plausible" : "text-muted-foreground",
                    )}
                  >
                    {STATUS_LABEL[item.status]}
                  </span>
                </div>
                {target && <p className="truncate font-mono text-[11px] text-muted-foreground" title={target}>{target}</p>}
                {item.status === "done" && item.summary && (
                  <p className="mt-1 text-[12px] text-muted-foreground">{item.summary}</p>
                )}
                {item.error && (item.status === "failed" || item.status === "skipped") && (
                  <p className={cn("mt-1 text-[12px]", item.status === "failed" ? "text-destructive" : "text-muted-foreground")}>
                    {item.error}
                  </p>
                )}
                {waiting && (
                  <div className="mt-2 space-y-2" role="group" aria-label={`Approve step ${item.index + 1}`}>
                    <p className="text-[12px] text-muted-foreground">
                      This step changes the graph{item.tool_name === "run_transform" ? " and may query external services" : ""}.
                    </p>
                    <div className="flex flex-wrap gap-1.5">
                      <Button size="sm" className="h-7 px-2.5" disabled={disabled} onClick={() => onApprove(item, false)}>
                        Run step
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-7 px-2.5"
                        disabled={disabled}
                        onClick={() => onApprove(item, true)}
                        title="Run this step and every remaining step without asking again"
                      >
                        Run all
                      </Button>
                      <Button size="sm" variant="ghost" className="h-7 px-2.5" disabled={disabled} onClick={() => onReject(item)}>
                        Skip
                      </Button>
                    </div>
                  </div>
                )}
              </div>
            </div>
          </li>
        );
      })}
    </ol>
  );
}
