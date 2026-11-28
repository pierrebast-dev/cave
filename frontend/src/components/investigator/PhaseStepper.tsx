import { Check, X } from "lucide-react";
import { cn } from "cn";
import { STEPPER_STAGES, stageStates } from "@/lib/agentRun";
import type { AgentRun } from "@/types/agent";

/** Plan → Running → Done, as an ordered list (screen readers get the current step). */
export function PhaseStepper({ run }: { run: AgentRun }) {
  const states = stageStates(run);
  return (
    <ol className="flex items-center gap-2" aria-label="Run progress">
      {STEPPER_STAGES.map((stage, index) => {
        const state = states[stage.id];
        return (
          <li
            key={stage.id}
            className="flex min-w-0 flex-1 items-center gap-2"
            aria-current={state === "current" ? "step" : undefined}
          >
            <span
              className={cn(
                "flex size-5 shrink-0 items-center justify-center rounded-full border text-[11px] font-medium",
                state === "complete" && "border-foreground bg-foreground text-background",
                state === "current" && "border-foreground text-foreground",
                state === "upcoming" && "border-border text-muted-foreground",
                state === "failed" && "border-destructive text-destructive",
              )}
              aria-hidden
            >
              {state === "complete" ? (
                <Check className="size-3" strokeWidth={2} />
              ) : state === "failed" ? (
                <X className="size-3" strokeWidth={2} />
              ) : (
                index + 1
              )}
            </span>
            <span
              className={cn(
                "truncate text-[12px]",
                state === "upcoming" ? "text-muted-foreground" : "text-foreground",
                state === "failed" && "text-destructive",
              )}
            >
              {stage.label}
              <span className="sr-only">
                {state === "complete" ? " (done)" : state === "current" ? " (in progress)" : state === "failed" ? " (stopped)" : ""}
              </span>
            </span>
            {index < STEPPER_STAGES.length - 1 && <span className="h-px min-w-3 flex-1 bg-border" aria-hidden />}
          </li>
        );
      })}
    </ol>
  );
}
