import { Link } from "react-router";
import { Bot, ChevronRight, PanelLeft, PanelRight, Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Kbd } from "@/components/ui/kbd";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useGraphStore } from "@/stores/graphStore";
import { useProjectStore } from "@/stores/projectStore";
import { useUIStore } from "@/stores/uiStore";
import { MOD_KEY, VIEWS } from "@/lib/views";
import { cn } from "cn";

/** Icon button with a tooltip (label + optional shortcut). */
function HeaderIconButton({
  label,
  shortcut,
  active,
  onClick,
  children,
}: {
  label: string;
  shortcut?: string;
  active?: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          variant="ghost"
          size="icon"
          aria-label={label}
          aria-pressed={active}
          onClick={onClick}
          className={cn(
            "size-8 text-muted-foreground hover:text-foreground",
            active && "bg-accent text-foreground",
          )}
        >
          {children}
        </Button>
      </TooltipTrigger>
      <TooltipContent side="bottom">
        {label}
        {shortcut && <Kbd className="ml-2">{shortcut}</Kbd>}
      </TooltipContent>
    </Tooltip>
  );
}

/**
 * Thin header: investigation name, view switch, search (⌘K), agent panel.
 * Everything else lives in the command palette or the per-view dock.
 */
export function AppHeader() {
  const currentProject = useProjectStore((s) => s.currentProject);
  const centerView = useGraphStore((s) => s.centerView);
  const setCenterView = useGraphStore((s) => s.setCenterView);
  const { leftOpen, rightOpen, rightMode, toggleLeft, toggleRight, setCommandOpen } =
    useUIStore();

  return (
    <header className="surface-float relative z-30 flex h-12 shrink-0 items-center gap-2 border-x-0 border-t-0 px-3">
      {/* Left: sidebar toggle + breadcrumb */}
      <div className="flex min-w-0 flex-1 items-center gap-1">
        <HeaderIconButton
          label={leftOpen ? "Hide sidebar" : "Show sidebar"}
          active={leftOpen}
          onClick={toggleLeft}
        >
          <PanelLeft className="size-4" />
        </HeaderIconButton>
        <Link
          to="/"
          className="rounded-md px-2 py-1 text-[13px] text-muted-foreground hover:bg-accent hover:text-foreground"
        >
          Cave
        </Link>
        <ChevronRight className="size-3.5 shrink-0 text-muted-foreground" />
        <h1 className="truncate px-1 text-[13px] font-medium text-foreground">
          {currentProject?.name ?? "Untitled"}
        </h1>
      </div>

      {/* Center: view switch (keys 1–4) */}
      <ToggleGroup
        type="single"
        value={centerView === "table" ? "" : centerView}
        onValueChange={(v: string) => v && setCenterView(v as (typeof VIEWS)[number]["id"])}
        aria-label="View"
        className="rounded-lg bg-background/60 p-0.5"
      >
        {VIEWS.map(({ id, label, icon: Icon, shortcut }) => (
          <Tooltip key={id}>
            <TooltipTrigger asChild>
              <ToggleGroupItem
                value={id}
                aria-label={label}
                className="h-7 gap-1.5 rounded-md px-3 text-[13px] text-muted-foreground aria-checked:bg-elevated aria-checked:text-foreground aria-checked:shadow-[inset_0_0_0_1px_var(--float-border)]"
              >
                <Icon className="size-4" />
                <span className="hidden md:inline">{label}</span>
              </ToggleGroupItem>
            </TooltipTrigger>
            <TooltipContent side="bottom">
              {label}
              <Kbd className="ml-2">{shortcut}</Kbd>
            </TooltipContent>
          </Tooltip>
        ))}
      </ToggleGroup>

      {/* Right: search, agent, inspector */}
      <div className="flex flex-1 items-center justify-end gap-1">
        <Button
          variant="outline"
          onClick={() => setCommandOpen(true)}
          className="h-8 w-44 justify-start gap-2 border-border bg-background/40 px-2.5 text-[13px] font-normal text-muted-foreground hover:text-foreground lg:w-56"
          aria-label="Search"
        >
          <Search className="size-4" />
          <span className="flex-1 text-left">Search…</span>
          <Kbd>{MOD_KEY} K</Kbd>
        </Button>
        <HeaderIconButton
          label="Agent"
          active={rightOpen && rightMode === "agent"}
          onClick={() => toggleRight("agent")}
        >
          <Bot className="size-4" />
        </HeaderIconButton>
        <HeaderIconButton
          label={rightOpen && rightMode === "inspector" ? "Hide inspector" : "Show inspector"}
          active={rightOpen && rightMode === "inspector"}
          onClick={() => toggleRight("inspector")}
        >
          <PanelRight className="size-4" />
        </HeaderIconButton>
      </div>
    </header>
  );
}
