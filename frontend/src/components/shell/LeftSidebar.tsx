import { useEffect, useMemo } from "react";
import { useNavigate } from "react-router";
import { Check, Folder, Layers, Plus } from "lucide-react";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Separator } from "@/components/ui/separator";
import { Button } from "@/components/ui/button";
import { EntityPalette } from "@/components/EntityPalette";
import { LazyLucideIcon } from "@/components/LazyLucideIcon";
import { useGraphStore } from "@/stores/graphStore";
import { useProjectStore } from "@/stores/projectStore";
import { ENTITY_TYPE_META, type EntityType } from "@/types/entity";
import { cn } from "cn";

function SectionTitle({ children, action }: { children: React.ReactNode; action?: React.ReactNode }) {
  return (
    <div className="flex h-8 items-center justify-between px-4">
      <h2 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">{children}</h2>
      {action}
    </div>
  );
}

/** Investigations list (each OGI "project" is one investigation). */
function InvestigationList() {
  const navigate = useNavigate();
  const { projects, currentProject, fetchProjects } = useProjectStore();

  useEffect(() => {
    if (projects.length === 0) void fetchProjects();
  }, [projects.length, fetchProjects]);

  return (
    <section aria-label="Investigations" className="py-2">
      <SectionTitle
        action={
          <Button
            variant="ghost"
            size="icon"
            className="size-6 text-muted-foreground"
            aria-label="All investigations"
            onClick={() => navigate("/")}
          >
            <Plus className="size-4" />
          </Button>
        }
      >
        Investigations
      </SectionTitle>
      <ul className="space-y-px px-2">
        {projects.map((p) => {
          const active = p.id === currentProject?.id;
          return (
            <li key={p.id}>
              <button
                onClick={() => navigate(`/projects/${p.id}`)}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[13px]",
                  active
                    ? "bg-accent text-foreground"
                    : "text-muted-foreground hover:bg-accent/60 hover:text-foreground",
                )}
              >
                <Folder className="size-4 shrink-0" />
                <span className="truncate">{p.name}</span>
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/** Named clusters arrive in step 4; this keeps the slot and its empty state. */
function ClusterList() {
  return (
    <section aria-label="Clusters" className="py-2">
      <SectionTitle>Clusters</SectionTitle>
      <div className="flex items-center gap-2 px-4 py-1.5 text-[13px] text-muted-foreground">
        <Layers className="size-4 shrink-0" />
        <span>No clusters yet.</span>
      </div>
    </section>
  );
}

/** Entity type filter: one row per type present in the graph, with counts. */
function TypeFilter() {
  const currentProject = useProjectStore((s) => s.currentProject);
  const entities = useGraphStore((s) => s.entities);
  const filterTypes = useGraphStore((s) => s.filterState.types);
  const setFilterState = useGraphStore((s) => s.setFilterState);

  const counts = useMemo(() => {
    const map = new Map<string, number>();
    for (const e of entities.values()) map.set(e.type, (map.get(e.type) ?? 0) + 1);
    return [...map.entries()].sort((a, b) => b[1] - a[1]);
  }, [entities]);

  const toggle = (type: string) => {
    if (!currentProject) return;
    const next = filterTypes.includes(type)
      ? filterTypes.filter((t) => t !== type)
      : [...filterTypes, type];
    setFilterState(currentProject.id, { types: next });
  };

  return (
    <section aria-label="Entity types" className="py-2">
      <SectionTitle
        action={
          filterTypes.length > 0 && currentProject ? (
            <button
              className="text-xs text-muted-foreground hover:text-foreground"
              onClick={() => setFilterState(currentProject.id, { types: [] })}
            >
              Clear
            </button>
          ) : undefined
        }
      >
        Types
      </SectionTitle>
      {counts.length === 0 ? (
        <p className="px-4 py-1.5 text-[13px] text-muted-foreground">No entities.</p>
      ) : (
        <ul className="space-y-px px-2">
          {counts.map(([type, count]) => {
            const on = filterTypes.includes(type);
            const meta = ENTITY_TYPE_META[type as EntityType];
            return (
              <li key={type}>
                <button
                  onClick={() => toggle(type)}
                  aria-pressed={on}
                  className={cn(
                    "flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[13px]",
                    on ? "bg-accent text-foreground" : "text-muted-foreground hover:bg-accent/60 hover:text-foreground",
                  )}
                >
                  <LazyLucideIcon name={meta?.icon ?? "circle"} className="size-4 shrink-0" />
                  <span className="flex-1 truncate">{type}</span>
                  {on && <Check className="size-3.5" />}
                  <span className="font-mono text-xs tabular-nums">{count}</span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

/** Left column: investigations, clusters, type filters, then the entity palette. */
export function LeftSidebar() {
  return (
    <aside className="flex h-full flex-col bg-sidebar" aria-label="Sidebar">
      <ScrollArea className="min-h-0 flex-[0_1_auto]">
        <InvestigationList />
        <Separator />
        <ClusterList />
        <Separator />
        <TypeFilter />
      </ScrollArea>
      <Separator />
      {/* Existing OGI palette (drag-to-add); restyled in step 4. */}
      <div className="min-h-[220px] flex-1 overflow-hidden">
        <EntityPalette />
      </div>
    </aside>
  );
}
