import { useMemo, useState } from "react";
import { useNavigate } from "react-router";
import {
  Bot,
  Download,
  FolderOpen,
  Keyboard,
  KeyRound,
  Layers,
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
import { matchesEntitySearch } from "@/lib/entitySearch";
import { groupSelection, selectClusterMembers } from "@/lib/clusterActions";
import { useClusterStore } from "@/stores/clusterStore";
import { MOD_KEY, VIEWS } from "@/lib/views";
import { ENTITY_TYPE_META, type EntityType } from "@/types/entity";

const MAX_ENTITY_RESULTS = 30;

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
 * secondary actions. Step 6 swaps the in-memory entity match for the
 * backend FTS5 search (notes + property values).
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

  // Own filtering (cmdk's would render every entity): cap the list size.
  const entityHits = useMemo(() => {
    const q = query.trim();
    if (!q) return [];
    const hits = [];
    for (const e of entities.values()) {
      if (matchesEntitySearch(e, q)) {
        hits.push(e);
        if (hits.length >= MAX_ENTITY_RESULTS) break;
      }
    }
    return hits;
  }, [entities, query]);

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
      description="Search entities and actions"
      showCloseButton={false}
      shouldFilter={false}
      className="top-[20%] translate-y-0 border-float-border bg-popover sm:max-w-xl"
    >
      <CommandInput
        placeholder="Search entities, views, actions…"
        value={query}
        onValueChange={setQuery}
      />
      {/* cmdk filtering is off: items are pre-filtered above. */}
      <CommandList className="max-h-[420px]">
        <CommandEmpty>No results.</CommandEmpty>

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
            {entityHits.length > 0 && <CommandSeparator />}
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
