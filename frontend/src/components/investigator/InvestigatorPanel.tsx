import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { Bot, Plus, RotateCcw, Settings2, Square } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Skeleton } from "@/components/ui/skeleton";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { EmptyState } from "@/components/shell/EmptyStates";
import { ApiKeySettings } from "@/components/ApiKeySettings";
import { useProjectStore } from "@/stores/projectStore";
import { useGraphStore } from "@/stores/graphStore";
import { RUN_POLL_INTERVAL_MS, useInvestigatorStore } from "@/stores/investigatorStore";
import { discoveredEntityCount, isRunActive, runStatusLine } from "@/lib/agentRun";
import { focusDiscoveredEntity } from "@/lib/focusEntity";
import type { AgentDiscovery, AgentPlanItem, ScopeConfig } from "@/types/agent";
import { AgentSettingsDialog } from "./AgentSettingsDialog";
import { AgentPromptForm } from "./AgentPromptForm";
import { DiscoveryList } from "./DiscoveryList";
import { PhaseStepper } from "./PhaseStepper";
import { PlanList } from "./PlanList";

function Section({ title, children, aside }: { title: string; children: React.ReactNode; aside?: React.ReactNode }) {
  return (
    <section className="space-y-2" aria-label={title}>
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="text-[11px] font-medium tracking-wide text-muted-foreground uppercase">{title}</h3>
        {aside}
      </div>
      {children}
    </section>
  );
}

function IconAction({ label, onClick, disabled, children }: { label: string; onClick: () => void; disabled?: boolean; children: React.ReactNode }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button variant="ghost" size="icon" className="size-7 text-muted-foreground" aria-label={label} onClick={onClick} disabled={disabled}>
          {children}
        </Button>
      </TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  );
}

/**
 * Agent side panel (docs/STEP5-SPEC.md §4): goal form, then a vertical list of
 * steps — phase stepper, plan items with live status and inline approvals,
 * discoveries as clickable cards, then the synthesis.
 */
export function InvestigatorPanel() {
  const currentProject = useProjectStore((state) => state.currentProject);
  const selectedNodeIds = useGraphStore((state) => state.selectedNodeIds);
  const loadGraph = useGraphStore((state) => state.loadGraph);
  const {
    projectId: storeProjectId,
    activeRun,
    isLoading,
    error,
    startRun,
    loadActiveRun,
    refreshRun,
    cancelRun,
    retryRun,
    approveStep,
    rejectStep,
    clearRun,
    reset,
  } = useInvestigatorStore();
  const [prompt, setPrompt] = useState("");
  const [scopeMode, setScopeMode] = useState<ScopeConfig["mode"]>("all");
  const [autoApprove, setAutoApprove] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const [showApiKeys, setShowApiKeys] = useState(false);
  const [apiKeyService, setApiKeyService] = useState<string | null>(null);

  const projectId = currentProject?.id ?? null;
  const runId = activeRun?.id ?? null;
  const active = isRunActive(activeRun);
  const discoveryCount = activeRun ? discoveredEntityCount(activeRun) : 0;
  // The first load for this project has not answered yet.
  const initialised = storeProjectId === projectId && !(isLoading && !activeRun);

  useEffect(() => {
    if (!projectId) {
      reset();
      return;
    }
    void loadActiveRun(projectId);
  }, [projectId, loadActiveRun, reset]);

  // Live progress: poll the run while it is active.
  useEffect(() => {
    if (!projectId || !runId || !active) return;
    const timer = setInterval(() => void refreshRun(projectId, runId), RUN_POLL_INTERVAL_MS);
    return () => clearInterval(timer);
  }, [projectId, runId, active, refreshRun]);

  // New entities land in the database: refresh the graph when the count grows.
  useEffect(() => {
    if (projectId && discoveryCount > 0) void loadGraph(projectId);
  }, [projectId, discoveryCount, loadGraph]);

  useEffect(() => {
    if (error) toast.error(error);
  }, [error]);

  const selectedEntityIds = useMemo(() => Array.from(selectedNodeIds), [selectedNodeIds]);

  if (!currentProject) {
    return <EmptyState icon={Bot} title="No investigation open." hint="Open an investigation to run the agent." />;
  }

  const handleStart = async () => {
    try {
      await startRun(
        currentProject.id,
        prompt.trim(),
        { mode: scopeMode, entity_ids: scopeMode === "selected" ? selectedEntityIds : [] },
        autoApprove,
      );
      setPrompt("");
    } catch {
      // The store surfaces the error as a toast.
    }
  };

  const handleApprove = (item: AgentPlanItem, approveAll: boolean) => {
    if (activeRun && item.step_id) void approveStep(currentProject.id, activeRun.id, item.step_id, approveAll);
  };
  const handleReject = (item: AgentPlanItem) => {
    if (activeRun && item.step_id) void rejectStep(currentProject.id, activeRun.id, item.step_id);
  };
  const handleSelectDiscovery = async (discovery: AgentDiscovery) => {
    const found = await focusDiscoveredEntity(currentProject.id, discovery.id);
    if (!found) toast.error(`"${discovery.value}" is no longer in the investigation.`);
  };

  const showForm = !activeRun;

  return (
    <div className="flex h-full flex-col">
      <div className="flex h-10 shrink-0 items-center gap-1 border-b border-border px-3">
        <p className="flex-1 truncate text-[12px] text-muted-foreground" aria-live="polite">
          {activeRun ? runStatusLine(activeRun) : "Ready"}
        </p>
        {active && (
          <IconAction label="Stop the run" onClick={() => void cancelRun(currentProject.id)} disabled={isLoading}>
            <Square className="size-3.5" strokeWidth={1.5} />
          </IconAction>
        )}
        {activeRun && !active && (
          <>
            <IconAction label="Run the same goal again" onClick={() => void retryRun(currentProject.id, activeRun.id)} disabled={isLoading}>
              <RotateCcw className="size-3.5" strokeWidth={1.5} />
            </IconAction>
            <IconAction label="New run" onClick={clearRun}>
              <Plus className="size-4" strokeWidth={1.5} />
            </IconAction>
          </>
        )}
        <IconAction label="Agent settings (provider, model, API key)" onClick={() => setShowSettings(true)}>
          <Settings2 className="size-4" strokeWidth={1.5} />
        </IconAction>
      </div>

      <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:block!">
        <div className="min-w-0 space-y-6 p-4 [overflow-wrap:anywhere]">
          {!initialised ? (
            <div className="space-y-2" aria-label="Loading">
              <Skeleton className="h-4 w-2/3" />
              <Skeleton className="h-16 w-full" />
            </div>
          ) : showForm ? (
            <>
              <div className="space-y-1 text-center">
                <div className="mx-auto mb-3 flex size-10 items-center justify-center rounded-xl border border-border bg-card">
                  <Bot className="size-5 text-muted-foreground" strokeWidth={1.5} />
                </div>
                <p className="text-[15px] font-medium text-foreground">Give the agent a goal.</p>
                <p className="text-[12px] text-balance text-muted-foreground">It plans a few steps, runs transforms, then writes a synthesis.</p>
              </div>
              <AgentPromptForm
                prompt={prompt}
                onPromptChange={setPrompt}
                scopeMode={scopeMode}
                onScopeModeChange={setScopeMode}
                selectedCount={selectedEntityIds.length}
                autoApprove={autoApprove}
                onAutoApproveChange={setAutoApprove}
                disabled={isLoading}
                onStart={() => void handleStart()}
              />
            </>
          ) : (
            activeRun && (
              <>
                <div className="space-y-3">
                  <p className="text-[13px] text-foreground">{activeRun.prompt}</p>
                  <PhaseStepper run={activeRun} />
                </div>

                <Section
                  title="Plan"
                  aside={
                    activeRun.plan.length > 0 && (
                      <span className="text-[11px] text-muted-foreground tabular-nums">
                        {activeRun.plan.filter((i) => ["done", "failed", "skipped"].includes(i.status)).length}/{activeRun.plan.length}
                      </span>
                    )
                  }
                >
                  {activeRun.phase === "plan" && active ? (
                    <div className="space-y-2" aria-label="Planning">
                      <Skeleton className="h-4 w-3/4" />
                      <Skeleton className="h-4 w-1/2" />
                      <Skeleton className="h-4 w-2/3" />
                    </div>
                  ) : activeRun.plan.length === 0 ? (
                    <p className="text-[12px] text-muted-foreground">No step was planned.</p>
                  ) : (
                    <PlanList items={activeRun.plan} disabled={isLoading} onApprove={handleApprove} onReject={handleReject} />
                  )}
                </Section>

                {(activeRun.plan.length > 0 || activeRun.discoveries.length > 0) && (
                  <Section
                    title="Discoveries"
                    aside={discoveryCount > 0 && <span className="text-[11px] text-muted-foreground tabular-nums">{discoveryCount}</span>}
                  >
                    <DiscoveryList discoveries={activeRun.discoveries} onSelect={(d) => void handleSelectDiscovery(d)} />
                  </Section>
                )}

                {(activeRun.summary || (activeRun.phase === "synthesis" && active)) && (
                  <Section title="Synthesis">
                    {activeRun.summary ? (
                      <p className="text-[13px] leading-relaxed whitespace-pre-wrap text-foreground">{activeRun.summary}</p>
                    ) : (
                      <div className="space-y-2" aria-label="Writing the synthesis">
                        <Skeleton className="h-4 w-full" />
                        <Skeleton className="h-4 w-5/6" />
                      </div>
                    )}
                  </Section>
                )}

                {activeRun.error && (
                  <div role="alert" className="rounded-lg border border-destructive/40 px-3 py-2 text-[12px] text-destructive">
                    {runStatusLine(activeRun)}
                  </div>
                )}
              </>
            )
          )}
        </div>
      </ScrollArea>

      <AgentSettingsDialog
        open={showSettings}
        projectId={currentProject.id}
        onClose={() => setShowSettings(false)}
        onOpenApiKeys={(serviceName) => {
          setApiKeyService(serviceName);
          setShowSettings(false);
          setShowApiKeys(true);
        }}
      />
      <ApiKeySettings open={showApiKeys} onClose={() => setShowApiKeys(false)} initialService={apiKeyService} />
    </div>
  );
}
