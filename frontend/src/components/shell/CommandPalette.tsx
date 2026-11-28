import { useMemo, useState } from "react";
import { useNavigate } from "react-router";
import {
  Bot,
  Download,
  FolderOpen,
  Keyboard,
  KeyRound,
  Layers,
  ScanSearch,
  StickyNote,
  PanelLeft,
  PanelRight,
  Redo2,
  Table,
  Undo2,
} from "lucide-react";
import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandSeparator,
  CommandShortcut,
} from "@/components/ui/command";
import { LazyLucideIcon } from "@/components/LazyLucideIcon";
import { useGraphStore } from "@/stores/graphStore";
import { useProjectStore } from "@/stores/projectStore";
import { useUIStore } from "@/stores/uiStore";
import { getSigmaRef } from "@/stores/sigmaRef";
import { matchesEntitySearch, parseSearchQuery } from "@/lib/entitySearch";
import { focusDiscoveredEntity } from "@/lib/focusEntity";
import { snippetParts } from "@/lib/resolution";
import { useBackendSearch } from "@/hooks/useBackendSearch";
import { useResolutionStore } from "@/stores/resolutionStore";
import type { SearchHit } from "@/types/resolution";
import { groupSelection, selectClusterMembers } from "@/lib/clusterActions";
import { useClusterStore } from "@/stores/clusterStore";
import { MOD_KEY, VIEWS } from "@/lib/views";
import { ENTITY_TYPE_META, type EntityType } from "@/types/entity";

const MAX_ENTITY_RESULTS = 30;

/** Snippet with the matched words in bold (ranges come from the backend). */
function Snippet({ hit }: { hit: SearchHit }) {
  if (!hit.snippet) return null;
  return (
    <span className="block truncate text-xs text-muted-foreground">
      {snippetParts(hit.snippet, hit.highlights).map((p, i) =>
        p.highlight ? (
          <mark key={i} className="bg-transparent font-medium text-foreground">
            {p.text}
          </mark>
        ) : (
          <span key={i}>{p.text}</span>
        ),
      )}
    </span>
  );
}

/** Center the graph camera on a node (no-op outside the graph view). */
function focusNode(id: string) {
  const sigma = getSigmaRef();
  const data = sigma?.getNodeDisplayData(id);
  if (!sigma || !data) return;
  const camera = sigma.getCamera();
  camera.animate(
    { x: data.x, y: data.y, ratio: Math.min(camera.getState().ratio, 0.8) },
    { duration: 200 },
  );
}

/**
 * ⌘K / Ctrl+K palette: find entities in the open investigation and run
 * secondary actions. Step 6: free text goes to the backend FTS5 search
 * (entity values, property values, notes). Filter syntax (`type:`, `tag:`,
 * `source:`) and a failed request fall back to the in-memory entity match.
 */
export function CommandPalette() {
  const navigate = useNavigate();
  const [query, setQuery] = useState("");
  const { commandOpen, setCommandOpen, toggleLeft, toggleRight, setShortcutsOpen, setExportImportOpen, setApiKeysOpen } =
    useUIStore();
  const currentProject = useProjectStore((s) => s.currentProject);
  const entities = useGraphStore((s) => s.entities);
  const setCenterView = useGraphStore((s) => s.setCenterView);
  const selectNode = useGraphStore((s) => s.selectNode);
  const performUndo = useGraphStore((s) => s.performUndo);
  const performRedo = useGraphStore((s) => s.performRedo);
  const selectionSize = useGraphStore((s) => s.selectedNodeIds.size);
  const clusters = useClusterStore((s) => s.clusters);
  const openMatches = useResolutionStore((s) => s.setDialogOpen);

  const parsed = parseSearchQuery(query);
  const usesFilters = parsed.typeTerms.length + parsed.tagTerms.length + parsed.sourceTerms.length > 0;
  const remote = useBackendSearch(commandOpen && !usesFilters ? currentProject?.id : null, query);
  const useLocal = usesFilters || remote.failed;
  const remoteEntityHits = useLocal ? [] : remote.hits.filter((h) => h.kind === "entity" && h.entity_id);
  const remoteNoteHits = useLocal ? [] : remote.hits.filter((h) => h.kind === "note");

  // Own filtering (cmdk's would render every entity): cap the list size.
  const entityHits = useMemo(() => {
    const q = query.trim();
    if (!q || !useLocal) return [];
    const hits = [];
    for (const e of entities.values()) {
      if (matchesEntitySearch(e, q)) {
        hits.push(e);
        if (hits.length >= MAX_ENTITY_RESULTS) break;
      }
    }
    return hits;
  }, [entities, query, useLocal]);

  const openEntity = (entityId: string) => {
    if (!currentProject) return;
    useUIStore.setState({ rightOpen: true, rightMode: "inspector" });
    void focusDiscoveredEntity(currentProject.id, entityId);
  };

  const q = query.trim().toLowerCase();
  const matches = (label: string) => !q || label.toLowerCase().includes(q);

  const run = (fn: () => void) => {
    setCommandOpen(false);
    setQuery("");
    fn();
  };

  const actions = [
    ...(selectionSize > 0
      ? [
          {
            label: `Group selection (${selectionSize})`,
            icon: Layers,
            shortcut: undefined as string | undefined,
            onSelect: () => groupSelection(),
          },
        ]
      : []),
    { label: "Find matches", icon: ScanSearch, onSelect: () => openMatches(true) },
    { label: "Toggle sidebar", icon: PanelLeft, onSelect: toggleLeft },
    { label: "Toggle inspector", icon: PanelRight, onSelect: () => toggleRight("inspector") },
    { label: "Open agent panel", icon: Bot, onSelect: () => toggleRight("agent") },
    { label: "Table view", icon: Table, onSelect: () => setCenterView("table") },
    { label: "Export / import", icon: Download, onSelect: () => setExportImportOpen(true) },
    { label: "API keys", icon: KeyRound, onSelect: () => setApiKeysOpen(true) },
    { label: "Keyboard shortcuts", icon: Keyboard, shortcut: "?", onSelect: () => setShortcutsOpen(true) },
    {
      label: "Undo",
      icon: Undo2,
      shortcut: `${MOD_KEY} Z`,
      onSelect: () => currentProject && void performUndo(currentProject.id),
    },
    {
      label: "Redo",
      icon: Redo2,
      shortcut: `${MOD_KEY} Y`,
      onSelect: () => currentProject && void performRedo(currentProject.id),
    },
    { label: "All investigations", icon: FolderOpen, onSelect: () => navigate("/") },
  ].filter((a) => matches(a.label));

  const clusterHits = clusters.filter((c) => matches(c.name) || matches(`cluster ${c.name}`)).slice(0, 8);

  const views = VIEWS.filter((v) => matches(v.label) || matches(`${v.label} view`));

  return (
    <CommandDialog
      open={commandOpen}
      onOpenChange={(open) => {
        setCommandOpen(open);
        if (!open) setQuery("");
      }}
      title="Search"
      description="Search entities, notes and actions"
      showCloseButton={false}
      shouldFilter={false}
      className="top-[20%] translate-y-0 border-float-border bg-popover sm:max-w-xl"
    >
      <CommandInput
        placeholder="Search entities, notes, properties, actions…"
        value={query}
        onValueChange={setQuery}
      />
      {/* cmdk filtering is off: items are pre-filtered above. */}
      <CommandList className="max-h-[420px]">
        <CommandEmpty>{remote.loading ? "Searching…" : "No results."}</CommandEmpty>

        {remoteEntityHits.length > 0 && (
          <CommandGroup heading="Entities">
            {remoteEntityHits.map((h) => (
              <CommandItem key={h.id} value={`entity:${h.id}`} onSelect={() => run(() => openEntity(h.entity_id!))}>
                <LazyLucideIcon
                  name={ENTITY_TYPE_META[h.entity_type as EntityType]?.icon ?? "circle"}
                  className="text-muted-foreground"
                />
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-mono text-[13px]">{h.title}</span>
                  {h.snippet && h.snippet !== h.title && <Snippet hit={h} />}
                </span>
                <span className="ml-auto shrink-0 text-xs text-muted-foreground">{h.entity_type}</span>
              </CommandItem>
            ))}
          </CommandGroup>
        )}

        {remoteNoteHits.length > 0 && (
          <CommandGroup heading="Notes">
            {remoteNoteHits.map((h) => (
              <CommandItem
                key={h.id}
                value={`note:${h.id}`}
                disabled={!h.entity_id}
                onSelect={() => h.entity_id && run(() => openEntity(h.entity_id!))}
              >
                <StickyNote className="text-muted-foreground" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[13px]">{h.title}</span>
                  <Snippet hit={h} />
                </span>
              </CommandItem>
            ))}
          </CommandGroup>
        )}

        {entityHits.length > 0 && (
          <CommandGroup heading="Entities">
            {entityHits.map((e) => (
              <CommandItem
                key={e.id}
                value={`entity:${e.id}`}
                onSelect={() =>
                  run(() => {
                    setCenterView("graph");
                    selectNode(e.id);
                    useUIStore.setState({ rightOpen: true, rightMode: "inspector" });
                    requestAnimationFrame(() => focusNode(e.id));
                  })
                }
              >
                <LazyLucideIcon
                  name={ENTITY_TYPE_META[e.type as EntityType]?.icon ?? "circle"}
                  className="text-muted-foreground"
                />
                <span className="truncate font-mono text-[13px]">{e.value}</span>
                <span className="ml-auto shrink-0 text-xs text-muted-foreground">{e.type}</span>
              </CommandItem>
            ))}
          </CommandGroup>
        )}

        {q && clusterHits.length > 0 && (
          <CommandGroup heading="Clusters">
            {clusterHits.map((c) => (
              <CommandItem
                key={c.id}
                value={`cluster:${c.id}`}
                onSelect={() =>
                  run(() => {
                    setCenterView("graph");
                    selectClusterMembers(c.id);
                  })
                }
              >
                <span className="size-2.5 shrink-0 rounded-full" style={{ backgroundColor: c.color }} aria-hidden />
                <span className="truncate">{c.name}</span>
                <span className="ml-auto shrink-0 font-mono text-xs text-muted-foreground">{c.entity_ids.length}</span>
              </CommandItem>
            ))}
          </CommandGroup>
        )}

        {views.length > 0 && (
          <>
            {entityHits.length + remoteEntityHits.length + remoteNoteHits.length > 0 && <CommandSeparator />}
            <CommandGroup heading="Views">
              {views.map(({ id, label, icon: Icon, shortcut }) => (
                <CommandItem key={id} value={`view:${id}`} onSelect={() => run(() => setCenterView(id))}>
                  <Icon className="text-muted-foreground" />
                  <span>{label}</span>
                  <CommandShortcut>{shortcut}</CommandShortcut>
                </CommandItem>
              ))}
            </CommandGroup>
          </>
        )}

        {actions.length > 0 && (
          <>
            <CommandSeparator />
            <CommandGroup heading="Actions">
              {actions.map(({ label, icon: Icon, shortcut, onSelect }) => (
                <CommandItem key={label} value={`action:${label}`} onSelect={() => run(onSelect)}>
                  <Icon className="text-muted-foreground" />
                  <span>{label}</span>
                  {shortcut && <CommandShortcut>{shortcut}</CommandShortcut>}
                </CommandItem>
              ))}
            </CommandGroup>
          </>
        )}
      </CommandList>
    </CommandDialog>
  );
}
