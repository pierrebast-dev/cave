import { useState } from "react";
import { toast } from "sonner";
import { Check, ChevronDown, ChevronRight, FoldVertical, Layers, MoreHorizontal, Palette, Pencil, Trash2, UnfoldVertical } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { addToCluster, clusterErrorMessage as errorMessage, groupSelection, selectClusterMembers } from "@/lib/clusterActions";
import { CLUSTER_COLORS, isClusterNameTaken, liveMembers, nextClusterColor, nextClusterName } from "@/lib/clusters";
import { useClusterStore } from "@/stores/clusterStore";
import { useGraphStore } from "@/stores/graphStore";
import { cn } from "cn";

export function ColorSwatches({ value, onChange }: { value: string; onChange: (color: string) => void }) {
  return (
    <div role="radiogroup" aria-label="Cluster colour" className="flex flex-wrap gap-1.5">
      {/* A colour set outside the palette (API / import) stays visible as the checked swatch. */}
      {[...((CLUSTER_COLORS as readonly string[]).includes(value.toUpperCase()) ? [] : [value.toUpperCase()]), ...CLUSTER_COLORS].map((color) => {
        const checked = value.toUpperCase() === color;
        return (
          <button
            key={color}
            type="button"
            role="radio"
            aria-checked={checked}
            aria-label={color}
            onClick={() => onChange(color)}
            className={cn(
              "flex size-6 items-center justify-center rounded-full ring-offset-2 ring-offset-popover transition-shadow",
              checked ? "ring-2 ring-foreground/80" : "hover:ring-1 hover:ring-foreground/40",
            )}
            style={{ backgroundColor: color }}
          >
            {checked && <Check className="size-3.5 text-background" strokeWidth={3} />}
          </button>
        );
      })}
    </div>
  );
}

/** Create (from a selection) and rename dialogs; the delete confirmation. Driven by clusterStore.dialog. */
export function ClusterDialogs() {
  const dialog = useClusterStore((s) => s.dialog);
  const closeDialog = useClusterStore((s) => s.closeDialog);
  // Remount the form whenever a dialog opens so its fields start from the right values.
  const key = dialog ? `${dialog.kind}:${"clusterId" in dialog ? dialog.clusterId : dialog.entityIds.join(",")}` : "none";
  return (
    <Dialog open={dialog !== null} onOpenChange={(open) => !open && closeDialog()}>
      {dialog && (
        <DialogContent className="sm:max-w-sm" showCloseButton={false}>
          {dialog.kind === "delete" ? (
            <DeleteClusterForm key={key} clusterId={dialog.clusterId} />
          ) : (
            <ClusterForm key={key} />
          )}
        </DialogContent>
      )}
    </Dialog>
  );
}

function ClusterForm() {
  const dialog = useClusterStore((s) => s.dialog);
  const clusters = useClusterStore((s) => s.clusters);
  const { create, update, closeDialog } = useClusterStore.getState();
  const editing = dialog?.kind === "rename" ? clusters.find((c) => c.id === dialog.clusterId) : undefined;
  const [name, setName] = useState(() => editing?.name ?? nextClusterName(clusters));
  const [color, setColor] = useState(() => editing?.color ?? nextClusterColor(clusters));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!dialog || dialog.kind === "delete") return null;

  const trimmed = name.trim();
  const taken = trimmed !== "" && isClusterNameTaken(clusters, trimmed, editing?.id);
  const count = dialog.kind === "create" ? dialog.entityIds.length : 0;

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!trimmed || taken) return;
    setSaving(true);
    setError(null);
    try {
      if (dialog.kind === "create") {
        const created = await create(trimmed, dialog.entityIds, color);
        toast.success(`Cluster “${created.name}” created`);
      } else if (editing) {
        await update(editing.id, { name: trimmed, color });
      }
      closeDialog();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={(e) => void submit(e)} className="grid gap-4">
      <DialogHeader>
        <DialogTitle className="text-[15px]">{dialog.kind === "create" ? "Group selection" : "Edit cluster"}</DialogTitle>
        <DialogDescription>
          {dialog.kind === "create"
            ? `New cluster with ${count === 1 ? "1 entity" : `${count} entities`}. Entities already in another cluster move to this one.`
            : "Rename the cluster or change its colour."}
        </DialogDescription>
      </DialogHeader>
      <div className="grid gap-2">
        <label htmlFor="cluster-name" className="text-xs text-muted-foreground">
          Name
        </label>
        <Input
          id="cluster-name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          maxLength={120}
          autoFocus
          aria-invalid={taken || undefined}
        />
        {taken && <p className="text-xs text-destructive">A cluster with this name already exists.</p>}
      </div>
      <div className="grid gap-2">
        <span className="text-xs text-muted-foreground">Colour</span>
        <ColorSwatches value={color} onChange={setColor} />
      </div>
      {error && <p className="text-xs text-destructive">{error}</p>}
      <DialogFooter>
        <Button type="button" variant="ghost" onClick={closeDialog}>
          Cancel
        </Button>
        <Button type="submit" disabled={!trimmed || taken || saving}>
          {dialog.kind === "create" ? "Create cluster" : "Save"}
        </Button>
      </DialogFooter>
    </form>
  );
}

function DeleteClusterForm({ clusterId }: { clusterId: string }) {
  const cluster = useClusterStore((s) => s.clusters.find((c) => c.id === clusterId));
  const { remove, closeDialog } = useClusterStore.getState();
  const confirm = async () => {
    closeDialog();
    try {
      await remove(clusterId);
      toast.success(`Cluster “${cluster?.name ?? ""}” deleted`);
    } catch (e) {
      toast.error(`Could not delete cluster: ${errorMessage(e)}`);
    }
  };
  return (
    <>
      <DialogHeader>
        <DialogTitle className="text-[15px]">Delete cluster “{cluster?.name}”?</DialogTitle>
        <DialogDescription>Its entities are kept; only the grouping is removed.</DialogDescription>
      </DialogHeader>
      <DialogFooter>
        <Button variant="ghost" onClick={closeDialog}>
          Cancel
        </Button>
        <Button variant="destructive" onClick={() => void confirm()} autoFocus>
          <Trash2 className="size-4" /> Delete
        </Button>
      </DialogFooter>
    </>
  );
}

/** Left sidebar: named clusters with colour dot, count, collapse toggle and a menu. */
export function ClusterList({ title }: { title: (action?: React.ReactNode) => React.ReactNode }) {
  const clusters = useClusterStore((s) => s.clusters);
  const loading = useClusterStore((s) => s.loading);
  const { openDialog, setCollapsed, recolor } = useClusterStore.getState();
  const graph = useGraphStore((s) => s.graph);
  const entities = useGraphStore((s) => s.entities);
  const selectedNodeIds = useGraphStore((s) => s.selectedNodeIds);

  const run = (promise: Promise<unknown>) =>
    void promise.catch((e: unknown) => toast.error(`Cluster update failed: ${errorMessage(e)}`));

  return (
    <section aria-label="Clusters" className="py-2">
      {title(
        <Button
          variant="ghost"
          size="sm"
          className="h-6 px-1.5 text-xs text-muted-foreground"
          disabled={selectedNodeIds.size === 0}
          title="Group the selected entities into a new cluster"
          onClick={() => groupSelection()}
        >
          Group
        </Button>,
      )}
      {clusters.length === 0 ? (
        <div className="flex items-center gap-2 px-4 py-1.5 text-[13px] text-muted-foreground">
          <Layers className="size-4 shrink-0" />
          <span>{loading ? "Loading…" : "No clusters yet."}</span>
        </div>
      ) : (
        <ul className="space-y-px px-2">
          {clusters.map((cluster) => {
            // Count follows the loaded graph (entities can be filtered out of a time window).
            const members = liveMembers(cluster, (id) => graph.hasNode(id));
            const count = entities.size ? members.length : cluster.entity_ids.length;
            const active = members.length > 0 && members.every((id) => selectedNodeIds.has(id));
            return (
              <li key={cluster.id} className="group/cluster flex items-center gap-0.5">
                <button
                  className="flex size-6 shrink-0 items-center justify-center rounded text-muted-foreground hover:bg-accent/60 hover:text-foreground"
                  aria-label={cluster.collapsed ? `Expand ${cluster.name}` : `Collapse ${cluster.name}`}
                  aria-expanded={!cluster.collapsed}
                  title={cluster.collapsed ? "Expand on canvas" : "Collapse to one node"}
                  onClick={() => run(setCollapsed(cluster.id, !cluster.collapsed))}
                >
                  {cluster.collapsed ? <ChevronRight className="size-3.5" /> : <ChevronDown className="size-3.5" />}
                </button>
                <button
                  onClick={() => selectClusterMembers(cluster.id)}
                  className={cn(
                    "flex min-w-0 flex-1 items-center gap-2 rounded-md px-1.5 py-1.5 text-left text-[13px]",
                    active ? "bg-accent text-foreground" : "text-muted-foreground hover:bg-accent/60 hover:text-foreground",
                  )}
                  title="Select members"
                >
                  <span className="size-2.5 shrink-0 rounded-full" style={{ backgroundColor: cluster.color }} aria-hidden />
                  <span className="flex-1 truncate">{cluster.name}</span>
                  <span className="font-mono text-xs tabular-nums">{count}</span>
                </button>
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <button
                      className="flex size-6 shrink-0 items-center justify-center rounded text-muted-foreground opacity-0 group-hover/cluster:opacity-100 hover:bg-accent/60 hover:text-foreground focus-visible:opacity-100 data-[state=open]:opacity-100"
                      aria-label={`${cluster.name} actions`}
                    >
                      <MoreHorizontal className="size-4" />
                    </button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent side="right" align="start" className="w-48">
                    <DropdownMenuItem onSelect={() => openDialog({ kind: "rename", clusterId: cluster.id })}>
                      <Pencil /> Rename…
                    </DropdownMenuItem>
                    <DropdownMenuSub>
                      <DropdownMenuSubTrigger>
                        <Palette /> Colour
                      </DropdownMenuSubTrigger>
                      <DropdownMenuSubContent className="p-2">
                        <ColorSwatches value={cluster.color} onChange={(color) => run(recolor(cluster.id, color))} />
                      </DropdownMenuSubContent>
                    </DropdownMenuSub>
                    <DropdownMenuItem onSelect={() => run(setCollapsed(cluster.id, !cluster.collapsed))}>
                      {cluster.collapsed ? <UnfoldVertical /> : <FoldVertical />}
                      {cluster.collapsed ? "Expand on canvas" : "Collapse to one node"}
                    </DropdownMenuItem>
                    {selectedNodeIds.size > 0 && (
                      <DropdownMenuItem onSelect={() => void addToCluster(cluster.id, [...selectedNodeIds])}>
                        <Layers /> Add selection
                      </DropdownMenuItem>
                    )}
                    <DropdownMenuSeparator />
                    <DropdownMenuItem
                      variant="destructive"
                      onSelect={() => openDialog({ kind: "delete", clusterId: cluster.id })}
                    >
                      <Trash2 /> Delete…
                    </DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
