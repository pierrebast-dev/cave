import { toast } from "sonner";
import { Crosshair, EyeOff, GitMerge, Link2, Loader2, RotateCcw, ScanSearch } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { LazyLucideIcon } from "@/components/LazyLucideIcon";
import { centerCameraOnNode } from "@/lib/graphCamera";
import { formatScore } from "@/lib/resolution";
import { useGraphStore } from "@/stores/graphStore";
import { useResolutionStore } from "@/stores/resolutionStore";
import { getSigmaRef } from "@/stores/sigmaRef";
import { ENTITY_TYPE_META, type EntityType } from "@/types/entity";
import type { Match, MatchEntity } from "@/types/resolution";

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** Select both entities of a pair on the graph and centre the camera on the first. */
async function focusPair(match: Match) {
  const graph = useGraphStore.getState();
  graph.setCenterView("graph");
  graph.selectNodes([...match.entity_ids], "replace");
  for (let attempt = 0; attempt < 20; attempt += 1) {
    if (centerCameraOnNode(getSigmaRef(), match.entity_ids[0])) return;
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
}

function EntityChip({ entity }: { entity: MatchEntity }) {
  return (
    <span className="flex min-w-0 items-center gap-1.5">
      <LazyLucideIcon
        name={ENTITY_TYPE_META[entity.type as EntityType]?.icon ?? "circle"}
        className="size-4 shrink-0 text-muted-foreground"
      />
      <span className="truncate font-mono text-[13px]" title={`${entity.type}: ${entity.value}`}>
        {entity.value}
      </span>
    </span>
  );
}

function MatchRow({ match, onClose }: { match: Match; onClose: () => void }) {
  const busy = useResolutionStore((s) => s.busyPair === match.pair_key);
  const dismiss = useResolutionStore((s) => s.dismiss);
  const merge = useResolutionStore((s) => s.merge);
  const [a, b] = match.entities;
  const canMerge = match.kind === "duplicate";

  const doMerge = async () => {
    // Keep the first entity (the API returns the pair in a stable order).
    if (!window.confirm(`Merge “${b.value}” into “${a.value}”? This cannot be undone.`)) return;
    try {
      const result = await merge(match, a.id);
      toast.success(`Merged into “${result.entity.value}”`, {
        description: `${plural(result.relationships_moved, "relationship")} and ${plural(result.notes_moved, "note")} moved.`,
      });
    } catch (err) {
      toast.error(`Merge failed: ${err instanceof Error ? err.message : String(err)}`);
    }
  };

  const doDismiss = async () => {
    try {
      await dismiss(match);
    } catch (err) {
      toast.error(`Could not ignore: ${err instanceof Error ? err.message : String(err)}`);
    }
  };

  return (
    <li className="rounded-lg border border-border bg-card p-3" data-testid="match-row">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1 space-y-1">
          <EntityChip entity={a} />
          <EntityChip entity={b} />
        </div>
        <div className="flex shrink-0 flex-col items-end gap-1">
          <span className="font-mono text-[15px] font-medium tabular-nums">{formatScore(match.score)}</span>
          <div className="flex gap-1">
            {match.strong && (
              <Badge variant="outline" className="border-foreground/40 px-1.5 py-0 text-[11px]" title="Score at or above the strong threshold">
                <Link2 /> Strong
              </Badge>
            )}
            <Badge variant="secondary" className="px-1.5 py-0 text-[11px]">
              {match.kind === "duplicate" ? "Duplicate" : "Shared attribute"}
            </Badge>
          </div>
        </div>
      </div>

      <ul className="mt-2 space-y-0.5 text-xs text-muted-foreground">
        {match.reasons.map((r) => (
          <li key={`${r.code}:${r.detail}`} className="flex gap-1.5">
            <span className="text-foreground/80">{r.label}</span>
            {r.detail && <span className="truncate font-mono">{r.detail}</span>}
          </li>
        ))}
        {match.connected && <li className="italic">Already linked on the graph</li>}
      </ul>

      <div className="mt-2 flex justify-end gap-1">
        <Button
          size="xs"
          variant="ghost"
          onClick={() => {
            onClose();
            void focusPair(match);
          }}
        >
          <Crosshair /> Focus
        </Button>
        <Button size="xs" variant="ghost" disabled={busy} onClick={() => void doDismiss()}>
          <EyeOff /> Ignore
        </Button>
        {canMerge && (
          <Button size="xs" variant="secondary" disabled={busy} onClick={() => void doMerge()}>
            {busy ? <Loader2 className="animate-spin" /> : <GitMerge />} Merge
          </Button>
        )}
      </div>
    </li>
  );
}

/**
 * "Find matches" (PLAN.md §À AJOUTER 2): likely duplicates and strong links,
 * with the reasons behind each score. Opened from the graph dock and ⌘K.
 */
export function MatchesDialog() {
  const { dialogOpen, setDialogOpen, matches, loading, error, dismissedCount, clearDismissals } =
    useResolutionStore();
  const close = () => setDialogOpen(false);
  const duplicates = matches.filter((m) => m.kind === "duplicate").length;

  return (
    <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
      <DialogContent className="gap-3 sm:max-w-xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 text-[15px]">
            <ScanSearch className="size-4" /> Find matches
          </DialogTitle>
          <DialogDescription>
            {loading && matches.length === 0
              ? "Scanning the investigation…"
              : matches.length === 0
                ? "No likely duplicates or shared attributes."
                : `${matches.length} match${matches.length === 1 ? "" : "es"}, ${duplicates} likely duplicate${duplicates === 1 ? "" : "s"}. Strong links are drawn thicker on the graph.`}
          </DialogDescription>
        </DialogHeader>

        {error && <p className="text-sm text-destructive">{error}</p>}

        {matches.length > 0 && (
          <div className="-mr-3 max-h-[60vh] overflow-y-auto overscroll-contain pr-3" data-testid="match-list">
            <ul className="space-y-2">
              {matches.map((m) => (
                <MatchRow key={m.pair_key} match={m} onClose={close} />
              ))}
            </ul>
          </div>
        )}

        {dismissedCount > 0 && (
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span>
              {dismissedCount} ignored pair{dismissedCount === 1 ? "" : "s"} hidden
            </span>
            <Button size="xs" variant="ghost" onClick={() => void clearDismissals()}>
              <RotateCcw /> Show again
            </Button>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
