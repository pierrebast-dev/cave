import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AgentDiscovery, AgentPlanItem } from "@/types/agent";
import { DiscoveryList } from "./DiscoveryList";
import { PlanList } from "./PlanList";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let cleanup: (() => void) | null = null;
afterEach(() => {
  cleanup?.();
  cleanup = null;
});

function render(node: React.ReactNode) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root: Root = createRoot(container);
  act(() => root.render(node));
  cleanup = () => {
    act(() => root.unmount());
    container.remove();
  };
  return container;
}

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

const discovery = (extra: Partial<AgentDiscovery>): AgentDiscovery => ({
  kind: "entity",
  id: "d1",
  plan_item_id: "item-0",
  plan_item_index: 0,
  entity_type: "Domain",
  value: "b.example",
  confidence: "probable",
  source_id: null,
  target_id: null,
  label: null,
  produced_by: "email_to_domain",
  created_at: null,
  ...extra,
});

describe("PlanList", () => {
  it("shows every status as text and the approval prompt inline", () => {
    const onApprove = vi.fn();
    const onReject = vi.fn();
    const container = render(
      <PlanList
        items={[
          item(0, "done", { summary: "Found b.example" }),
          item(1, "failed", { error: "timeout" }),
          item(2, "waiting_approval"),
          item(3, "pending"),
        ]}
        onApprove={onApprove}
        onReject={onReject}
      />,
    );
    const text = container.textContent ?? "";
    expect(text).toContain("Done");
    expect(text).toContain("Found b.example");
    expect(text).toContain("Failed");
    expect(text).toContain("timeout");
    expect(text).toContain("Needs approval");
    expect(text).toContain("Pending");
    expect(container.querySelectorAll("li")).toHaveLength(4);

    const buttons = Array.from(container.querySelectorAll("button"));
    expect(buttons.map((b) => b.textContent)).toEqual(["Run step", "Run all", "Skip"]);
    act(() => buttons[0].click());
    act(() => buttons[1].click());
    act(() => buttons[2].click());
    expect(onApprove).toHaveBeenNthCalledWith(1, expect.objectContaining({ id: "item-2" }), false);
    expect(onApprove).toHaveBeenNthCalledWith(2, expect.objectContaining({ id: "item-2" }), true);
    expect(onReject).toHaveBeenCalledWith(expect.objectContaining({ id: "item-2" }));
  });
});

describe("DiscoveryList", () => {
  it("renders entity cards as buttons with a confidence label and counts edges", () => {
    const onSelect = vi.fn();
    const container = render(
      <DiscoveryList
        discoveries={[discovery({}), discovery({ kind: "edge", id: "edge-1", entity_type: null, value: null })]}
        onSelect={onSelect}
      />,
    );
    const [card] = Array.from(container.querySelectorAll("button"));
    expect(card.getAttribute("aria-label")).toBe("Show Domain b.example on the graph");
    expect(card.textContent).toContain("Probable");
    expect(card.textContent).toContain("step 1");
    expect(container.textContent).toContain("+ 1 new relationship");
    act(() => card.click());
    expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ id: "d1" }));
  });

  it("has a calm empty state", () => {
    const container = render(<DiscoveryList discoveries={[]} onSelect={() => {}} />);
    expect(container.textContent).toBe("No new entities yet.");
  });
});
