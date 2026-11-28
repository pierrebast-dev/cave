/**
 * Pure helpers for the agent panel (docs/STEP5-SPEC.md §4). Kept free of React so
 * they can be unit-tested.
 */
import type { AgentPlanItem, AgentRun, AgentRunStatus } from "@/types/agent";
import type { Confidence } from "@/types/entity";
import { CONFIDENCE_LEVELS } from "@/types/entity";

export function isConfidence(value: unknown): value is Confidence {
  return typeof value === "string" && (CONFIDENCE_LEVELS as string[]).includes(value);
}

export const ACTIVE_RUN_STATUSES: AgentRunStatus[] = ["pending", "running", "paused"];

export function isRunActive(run: AgentRun | null | undefined): boolean {
  return Boolean(run && ACTIVE_RUN_STATUSES.includes(run.status));
}

/** The three steps of the phase stepper. */
export type StepperStage = "plan" | "run" | "done";
export type StageState = "upcoming" | "current" | "complete" | "failed";

export const STEPPER_STAGES: { id: StepperStage; label: string }[] = [
  { id: "plan", label: "Plan" },
  { id: "run", label: "Running" },
  { id: "done", label: "Done" },
];

/** State of each stepper stage for a run (synthesis counts as the end of "Running"). */
export function stageStates(run: AgentRun): Record<StepperStage, StageState> {
  const failed = run.status === "failed" || run.status === "cancelled";
  const order: StepperStage[] = ["plan", "run", "done"];
  let current: StepperStage;
  if (run.status === "completed" || run.phase === "done") current = "done";
  else if (run.phase === "plan") current = "plan";
  else current = "run";

  const index = order.indexOf(current);
  const states = {} as Record<StepperStage, StageState>;
  order.forEach((stage, i) => {
    if (i < index) states[stage] = "complete";
    else if (i > index) states[stage] = "upcoming";
    else if (stage === "done") states[stage] = failed ? "failed" : "complete";
    else states[stage] = failed ? "failed" : "current";
  });
  return states;
}

export interface PlanProgress {
  total: number;
  finished: number;
  done: number;
  failed: number;
  skipped: number;
}

export function planProgress(plan: AgentPlanItem[]): PlanProgress {
  const count = (status: AgentPlanItem["status"]) => plan.filter((item) => item.status === status).length;
  const done = count("done");
  const failed = count("failed");
  const skipped = count("skipped");
  return { total: plan.length, finished: done + failed + skipped, done, failed, skipped };
}

/** The plan item currently waiting for the analyst, if any. */
export function waitingItem(run: AgentRun | null | undefined): AgentPlanItem | null {
  if (!run) return null;
  return run.plan.find((item) => item.status === "waiting_approval" && item.step_id) ?? null;
}

/** One-line status shown under the stepper. */
export function runStatusLine(run: AgentRun): string {
  const progress = planProgress(run.plan);
  switch (run.status) {
    case "completed":
      return `Done · ${progress.done}/${progress.total} steps · ${discoveredEntityCount(run)} new`;
    case "failed": {
      const where = run.phase === "plan" ? " while planning" : run.phase === "synthesis" ? " while writing the synthesis" : "";
      return run.error ? `Failed${where}: ${run.error}` : `The run failed${where}.`;
    }
    case "cancelled":
      return "Cancelled.";
    case "paused":
      return waitingItem(run) ? "Waiting for your approval." : "Paused.";
    default:
      if (run.phase === "plan") return "Planning…";
      if (run.phase === "synthesis") return "Writing the synthesis…";
      return `Running step ${Math.min(progress.finished + 1, progress.total)} of ${progress.total}…`;
  }
}

export function discoveredEntityCount(run: AgentRun): number {
  return run.discoveries.filter((d) => d.kind === "entity").length;
}
