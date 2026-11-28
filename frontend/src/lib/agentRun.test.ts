import { describe, expect, it } from "vitest";
import type { AgentPlanItem, AgentRun } from "@/types/agent";
import { discoveredEntityCount, planProgress, runStatusLine, stageStates, waitingItem } from "./agentRun";

function item(index: number, status: AgentPlanItem["status"], extra: Partial<AgentPlanItem> = {}): AgentPlanItem {
  return {
    id: `item-${index}`,
    index,
    title: `Step ${index + 1}`,
    tool_name: "run_transform",
    tool_params: {},
    transform_name: "email_to_domain",
    entity_id: "e1",
    entity_value: "a@b.example",
    status,
    step_id: `step-${index}`,
    summary: null,
    error: null,
    discovery_count: 0,
    started_at: null,
    completed_at: null,
    ...extra,
  };
}

function run(extra: Partial<AgentRun> = {}): AgentRun {
  return {
    id: "r1",
    project_id: "p1",
    user_id: "u1",
    status: "running",
    phase: "execute",
    scope: { mode: "all", entity_ids: [] },
    prompt: "goal",
    provider: "ollama",
    model: "llama3.1",
    config: {},
    budget: {},
    usage: { steps_used: 0, transforms_run: 0, llm_calls: 0, prompt_tokens: 0, completion_tokens: 0 },
    summary: null,
    error: null,
    plan: [],
    discoveries: [],
    created_at: "2026-11-27T00:00:00Z",
    updated_at: "2026-11-27T00:00:00Z",
    completed_at: null,
    ...extra,
  };
}

describe("stageStates", () => {
  it("marks the plan stage current while planning", () => {
    expect(stageStates(run({ status: "pending", phase: "plan" }))).toEqual({
      plan: "current",
      run: "upcoming",
      done: "upcoming",
    });
  });

  it("treats execute and synthesis as the Running stage", () => {
    expect(stageStates(run({ phase: "execute" })).run).toBe("current");
    expect(stageStates(run({ phase: "synthesis" }))).toEqual({ plan: "complete", run: "current", done: "upcoming" });
  });

  it("completes every stage when the run is done", () => {
    expect(stageStates(run({ status: "completed", phase: "done" }))).toEqual({
      plan: "complete",
      run: "complete",
      done: "complete",
    });
  });

  it("marks the stage where a run stopped as failed", () => {
    expect(stageStates(run({ status: "failed", phase: "plan" })).plan).toBe("failed");
    expect(stageStates(run({ status: "failed", phase: "execute" }))).toEqual({
      plan: "complete",
      run: "failed",
      done: "upcoming",
    });
    expect(stageStates(run({ status: "cancelled", phase: "done" })).done).toBe("failed");
  });
});

describe("plan helpers", () => {
  const plan = [item(0, "done"), item(1, "failed"), item(2, "skipped"), item(3, "waiting_approval"), item(4, "pending")];

  it("counts progress", () => {
    expect(planProgress(plan)).toEqual({ total: 5, finished: 3, done: 1, failed: 1, skipped: 1 });
  });

  it("finds the item waiting for approval", () => {
    expect(waitingItem(run({ plan }))?.id).toBe("item-3");
    expect(waitingItem(run({ plan: [item(0, "waiting_approval", { step_id: null })] }))).toBeNull();
    expect(waitingItem(null)).toBeNull();
  });

  it("describes the run in one line", () => {
    expect(runStatusLine(run({ status: "pending", phase: "plan" }))).toBe("Planning…");
    expect(runStatusLine(run({ plan }))).toBe("Running step 4 of 5…");
    expect(runStatusLine(run({ status: "paused", plan }))).toBe("Waiting for your approval.");
    expect(runStatusLine(run({ phase: "synthesis" }))).toBe("Writing the synthesis…");
    expect(runStatusLine(run({ status: "failed", error: "boom" }))).toBe("Failed: boom");
    expect(runStatusLine(run({ status: "failed", phase: "synthesis", error: "boom" }))).toBe(
      "Failed while writing the synthesis: boom",
    );
  });

  it("counts only entity discoveries", () => {
    const discoveries = [
      { kind: "entity", id: "a" },
      { kind: "edge", id: "b" },
      { kind: "entity", id: "c" },
    ] as AgentRun["discoveries"];
    const done = run({ status: "completed", phase: "done", plan: [item(0, "done")], discoveries });
    expect(discoveredEntityCount(done)).toBe(2);
    expect(runStatusLine(done)).toBe("Done · 1/1 steps · 2 new");
  });
});
