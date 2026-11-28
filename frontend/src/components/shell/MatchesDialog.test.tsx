import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "../../api/client";
import { useResolutionStore } from "../../stores/resolutionStore";
import type { Match, MatchList } from "../../types/resolution";
import { MatchesDialog } from "./MatchesDialog";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

vi.mock("../../api/client", () => ({
  api: {
    resolution: {
      matches: vi.fn(),
      dismiss: vi.fn(),
      clearDismissals: vi.fn(),
      merge: vi.fn(),
    },
    clusters: { list: vi.fn().mockResolvedValue([]) },
  },
}));

vi.mock("sonner", () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

const A = "11111111-1111-1111-1111-111111111111";
const B = "22222222-2222-2222-2222-222222222222";
const C = "33333333-3333-3333-3333-333333333333";

function makeMatch(overrides: Partial<Match> = {}): Match {
  return {
    pair_key: `${A}:${B}`,
    entity_ids: [A, B],
    entities: [
      { id: A, type: "Email Address", value: "jean.dupont@example.fr" },
      { id: B, type: "Email Address", value: "Jean.Dupont@Example.fr " },
    ],
    score: 0.95,
    strong: true,
    kind: "duplicate",
    connected: false,
    reasons: [{ code: "same_email", label: "Same email", detail: "jean.dupont@example.fr", weight: 0.95 }],
    ...overrides,
  };
}

function list(matches: Match[], dismissed = 0): MatchList {
  return { matches, total: matches.length, entity_count: 3, strong_threshold: 0.8, dismissed_count: dismissed };
}

describe("MatchesDialog", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    vi.clearAllMocks();
    useResolutionStore.getState().reset();
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    document.body.innerHTML = "";
  });

  it("lists matches with score, reasons and actions", async () => {
    const link = makeMatch({
      pair_key: `${A}:${C}`,
      entity_ids: [A, C],
      entities: [
        { id: A, type: "Person", value: "Jean Dupont" },
        { id: C, type: "Organization", value: "Dupont SARL" },
      ],
      score: 0.55,
      strong: false,
      kind: "link",
      reasons: [{ code: "shared_property", label: "Shared address", detail: "12 rue X", weight: 0.55 }],
    });
    vi.mocked(api.resolution.matches).mockResolvedValue(list([makeMatch(), link], 2));

    await act(async () => {
      root.render(<MatchesDialog />);
    });
    await act(async () => {
      useResolutionStore.setState({ projectId: "p1" });
      useResolutionStore.getState().setDialogOpen(true);
    });

    expect(api.resolution.matches).toHaveBeenCalledWith("p1");
    const rows = document.querySelectorAll("[data-testid='match-row']");
    expect(rows).toHaveLength(2);
    expect(rows[0].textContent).toContain("95%");
    expect(rows[0].textContent).toContain("Strong");
    expect(rows[0].textContent).toContain("Same email");
    expect(rows[0].textContent).toContain("Merge");
    // Links (different types) cannot be merged.
    expect(rows[1].textContent).toContain("Shared attribute");
    expect(rows[1].textContent).not.toContain("Merge");
    expect(document.body.textContent).toContain("2 ignored pairs hidden");
    expect(useResolutionStore.getState().strongPairs.has(`${A}:${B}`)).toBe(true);
  });

  it("ignore removes the pair and calls the API", async () => {
    vi.mocked(api.resolution.matches).mockResolvedValue(list([makeMatch()]));
    vi.mocked(api.resolution.dismiss).mockResolvedValue(undefined);

    await act(async () => {
      root.render(<MatchesDialog />);
    });
    await act(async () => {
      useResolutionStore.setState({ projectId: "p1" });
      useResolutionStore.getState().setDialogOpen(true);
    });

    const ignore = [...document.querySelectorAll("button")].find((b) => b.textContent?.includes("Ignore"));
    expect(ignore).toBeTruthy();
    await act(async () => {
      ignore!.click();
    });

    expect(api.resolution.dismiss).toHaveBeenCalledWith("p1", [A, B]);
    expect(document.querySelectorAll("[data-testid='match-row']")).toHaveLength(0);
    expect(useResolutionStore.getState().strongPairs.size).toBe(0);
    expect(document.body.textContent).toContain("1 ignored pair hidden");
  });

  it("shows the empty state", async () => {
    vi.mocked(api.resolution.matches).mockResolvedValue(list([]));
    await act(async () => {
      root.render(<MatchesDialog />);
    });
    await act(async () => {
      useResolutionStore.setState({ projectId: "p1" });
      useResolutionStore.getState().setDialogOpen(true);
    });
    expect(document.body.textContent).toContain("No likely duplicates or shared attributes.");
  });
});
