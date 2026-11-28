import { useId } from "react";
import { Play } from "lucide-react";
import { cn } from "cn";
import { Button } from "@/components/ui/button";
import type { ScopeConfig } from "@/types/agent";

interface AgentPromptFormProps {
  prompt: string;
  onPromptChange: (value: string) => void;
  scopeMode: ScopeConfig["mode"];
  onScopeModeChange: (value: ScopeConfig["mode"]) => void;
  selectedCount: number;
  autoApprove: boolean;
  onAutoApproveChange: (value: boolean) => void;
  disabled?: boolean;
  onStart: () => void;
}

/** Goal + scope + "ask before each step" toggle. ⌘/Ctrl+Enter starts the run. */
export function AgentPromptForm({
  prompt,
  onPromptChange,
  scopeMode,
  onScopeModeChange,
  selectedCount,
  autoApprove,
  onAutoApproveChange,
  disabled = false,
  onStart,
}: AgentPromptFormProps) {
  const promptId = useId();
  const hintId = useId();
  const canStart = !disabled && prompt.trim().length > 0 && !(scopeMode === "selected" && selectedCount === 0);

  const scopeOption = (mode: ScopeConfig["mode"], label: string, optionDisabled = false) => (
    <label
      className={cn(
        "flex flex-1 cursor-pointer items-center justify-center rounded-md px-2 py-1 text-[12px] transition-colors duration-150",
        "has-[:focus-visible]:ring-[3px] has-[:focus-visible]:ring-ring/50",
        scopeMode === mode ? "bg-accent text-foreground" : "text-muted-foreground hover:text-foreground",
        optionDisabled && "cursor-not-allowed opacity-50",
      )}
    >
      <input
        type="radio"
        name={`${promptId}-scope`}
        className="sr-only"
        checked={scopeMode === mode}
        onChange={() => onScopeModeChange(mode)}
        disabled={disabled || optionDisabled}
      />
      {label}
    </label>
  );

  return (
    <form
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (canStart) onStart();
      }}
    >
      <label htmlFor={promptId} className="block text-[13px] font-medium text-foreground">
        Goal
      </label>
      <textarea
        id={promptId}
        value={prompt}
        onChange={(event) => onPromptChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && (event.metaKey || event.ctrlKey) && canStart) {
            event.preventDefault();
            onStart();
          }
        }}
        disabled={disabled}
        rows={3}
        aria-describedby={hintId}
        placeholder="e.g. Map the relatives of Jean Martin and their contact details."
        className="w-full resize-y rounded-lg border border-input bg-background px-3 py-2 text-[13px] text-foreground outline-none transition-colors duration-150 placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:opacity-50"
      />
      <fieldset className="space-y-1.5">
        <legend className="sr-only">Scope</legend>
        <div className="flex gap-1 rounded-lg border border-border bg-background p-0.5">
          {scopeOption("all", "Whole investigation")}
          {scopeOption("selected", `Selection (${selectedCount})`, selectedCount === 0)}
        </div>
      </fieldset>
      <label className="flex cursor-pointer items-center gap-2 text-[12px] text-muted-foreground">
        <input
          type="checkbox"
          checked={!autoApprove}
          onChange={(event) => onAutoApproveChange(!event.target.checked)}
          disabled={disabled}
          className="size-3.5 accent-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
        />
        Ask before each step that changes the graph
      </label>
      <div className="flex items-center justify-between gap-2">
        <p id={hintId} className="text-[11px] text-muted-foreground">
          <kbd className="font-sans">⌘/Ctrl</kbd> + <kbd className="font-sans">Enter</kbd> to start
        </p>
        <Button type="submit" size="sm" disabled={!canStart}>
          <Play className="size-3.5" strokeWidth={1.5} /> Start
        </Button>
      </div>
    </form>
  );
}
