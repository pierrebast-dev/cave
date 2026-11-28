import { ChevronRight } from "lucide-react";
import { ConfidenceBadge } from "@/components/ConfidenceBadge";
import { LazyLucideIcon } from "@/components/LazyLucideIcon";
import { isConfidence } from "@/lib/agentRun";
import { ENTITY_TYPE_META, type EntityType } from "@/types/entity";
import type { AgentDiscovery } from "@/types/agent";

function iconFor(entityType: string | null): string {
  return (entityType && ENTITY_TYPE_META[entityType as EntityType]?.icon) || "circle";
}

interface DiscoveryListProps {
  discoveries: AgentDiscovery[];
  onSelect: (discovery: AgentDiscovery) => void;
}

/** Entities created by the run: each card selects the entity and centres the graph on it. */
export function DiscoveryList({ discoveries, onSelect }: DiscoveryListProps) {
  const entities = discoveries.filter((d) => d.kind === "entity");
  const edgeCount = discoveries.length - entities.length;
  if (entities.length === 0) {
    return <p className="text-[12px] text-muted-foreground">No new entities yet.</p>;
  }
  return (
    <div className="space-y-2">
      <ul className="space-y-1.5" aria-label="Discovered entities">
        {entities.map((d) => (
          <li key={d.id}>
            <button
              type="button"
              onClick={() => onSelect(d)}
              className="group flex w-full items-center gap-3 rounded-lg border border-border bg-card px-3 py-2 text-left transition-colors duration-150 hover:bg-accent focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
              aria-label={`Show ${d.entity_type ?? "entity"} ${d.value ?? ""} on the graph`}
            >
              <span className="flex size-7 shrink-0 items-center justify-center rounded-full border border-border bg-background">
                <LazyLucideIcon name={iconFor(d.entity_type)} className="size-3.5 text-foreground" strokeWidth={1.5} />
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate font-mono text-[12px] text-foreground" title={d.value ?? ""}>
                  {d.value}
                </span>
                <span className="block truncate text-[11px] text-muted-foreground">
                  {d.entity_type}
                  {d.plan_item_index !== null && ` · step ${d.plan_item_index + 1}`}
                  {d.produced_by && ` · ${d.produced_by}`}
                </span>
              </span>
              {isConfidence(d.confidence) && <ConfidenceBadge confidence={d.confidence} />}
              <ChevronRight
                className="size-4 shrink-0 text-muted-foreground transition-transform duration-150 group-hover:translate-x-0.5 motion-reduce:transition-none"
                strokeWidth={1.5}
                aria-hidden
              />
            </button>
          </li>
        ))}
      </ul>
      {edgeCount > 0 && (
        <p className="text-[11px] text-muted-foreground">
          + {edgeCount} new relationship{edgeCount > 1 ? "s" : ""}
        </p>
      )}
    </div>
  );
}
