from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from ogi.agent.models import (
    AgentRun,
    AgentProjectMemoryRead,
    AgentRunPhase,
    AgentRunRead,
    AgentRunStatus,
    AgentStep,
    AgentStepStatus,
    AgentStepType,
    BudgetConfig,
    PlanItemStatus,
    ScopeConfig,
    StartAgentRunRequest,
    StepApprovalRequest,
    UsageInfo,
)
from ogi.agent.llm_provider import (
    SUPPORTED_PROVIDERS,
    list_provider_models,
    normalize_provider,
    provider_service_name,
    test_provider_settings,
)
from ogi.agent.settings_models import (
    AgentModelCatalog,
    AgentSettingsRead,
    AgentSettingsTestRequest,
    AgentSettingsTestResult,
    AgentSettingsUpdate,
)
from ogi.agent.settings_store import AgentSettingsStore
from ogi.agent.orchestrator import (
    build_agent_event,
    publish_agent_event,
    record_approval_wait,
    schedule_next_step,
    skip_open_plan_items,
    update_plan_item,
)
from ogi.agent.store import AgentRunStore, AgentStepStore
from ogi.api.dependencies import (
    require_project,
    get_agent_project_memory_store,
    get_agent_run_store,
    get_agent_settings_store,
    get_agent_step_store,
    get_audit_log_store,
    get_api_key_store,
)
from ogi.agent.project_memory_store import AgentProjectMemoryStore
from ogi.config import settings
from ogi.models import AuditLogCreate
from ogi.store.api_key_store import ApiKeyStore
from ogi.store.audit_log_store import AuditLogStore
from ogi.local_user import LOCAL_USER_ID
from ogi.models.project import Project

router = APIRouter(prefix="/projects/{project_id}/agent", tags=["agent"])

LLM_PROVIDER_SERVICE_MAP = {
    "openai": "openai",
    "gemini": "gemini",
    "anthropic": "anthropic",
    "claude": "anthropic",
    "ollama": "",
}


def _enum_value(value: object) -> str:
    return value.value if hasattr(value, "value") else str(value)


def _default_budget(payload: BudgetConfig | None) -> dict[str, int]:
    requested = payload or BudgetConfig()
    max_steps = requested.max_steps or settings.agent_default_max_steps
    max_transforms = requested.max_transforms or settings.agent_default_max_transforms
    max_runtime_sec = requested.max_runtime_sec or settings.agent_default_max_runtime_sec
    return {
        "max_steps": min(max_steps, settings.agent_max_max_steps),
        "max_transforms": min(max_transforms, settings.agent_max_max_transforms),
        "max_runtime_sec": min(max_runtime_sec, settings.agent_max_max_runtime_sec),
    }


def _summarize_attempted_actions_for_retry(source_run: AgentRun) -> list[str]:
    """Plan items the previous run already executed (fed to the next planner)."""
    summaries: list[str] = []
    for item in source_run.plan or []:
        if item.get("status") in (PlanItemStatus.DONE.value, PlanItemStatus.FAILED.value):
            summaries.append(f"{item.get('tool_name')} {item.get('transform_name') or ''} on "
                             f"{item.get('entity_value') or item.get('entity_id')} [{item.get('status')}]")
    return summaries[-12:]


def _plan_step(run_id: UUID) -> AgentStep:
    return AgentStep(run_id=run_id, step_number=1, type=AgentStepType.PLAN, status=AgentStepStatus.PENDING)

async def _build_agent_settings_response(
    *,
    store: AgentSettingsStore,
    api_key_store: ApiKeyStore,
    user_id: UUID,
) -> AgentSettingsRead:
    saved = await store.get_for_user(user_id)
    provider = normalize_provider(saved.provider if saved and saved.provider else settings.llm_provider)
    model = (saved.model if saved and saved.model else settings.llm_model).strip()
    service_name = provider_service_name(provider)
    has_api_key = bool(service_name) and bool(await api_key_store.get_key(user_id, service_name))
    return AgentSettingsRead(provider=provider, model=model, has_api_key=has_api_key)

async def _load_run_or_404(project_id: UUID, run_id: UUID, store: AgentRunStore) -> AgentRun:
    run = await store.get(run_id)
    if run is None or run.project_id != project_id:
        raise HTTPException(status_code=404, detail="Agent run not found")
    return run


async def _load_step_or_404(run_id: UUID, step_id: UUID, store: AgentStepStore) -> AgentStep:
    step = await store.get(step_id)
    if step is None or step.run_id != run_id:
        raise HTTPException(status_code=404, detail="Agent step not found")
    return step


@router.post("/start", response_model=AgentRunRead, status_code=201)
async def start_agent_run(
    project_id: UUID,
    data: StartAgentRunRequest,
    _project: Project = Depends(require_project),
    run_store: AgentRunStore = Depends(get_agent_run_store),
    step_store: AgentStepStore = Depends(get_agent_step_store),
    settings_store: AgentSettingsStore = Depends(get_agent_settings_store),
    audit_store: AuditLogStore = Depends(get_audit_log_store),
) -> AgentRunRead:
    if not data.prompt.strip():
        raise HTTPException(status_code=400, detail="Prompt is required")
    if data.scope.mode == "selected" and len(data.scope.entity_ids) == 0:
        raise HTTPException(status_code=400, detail="Selected scope requires entity_ids")

    active = await run_store.get_active_for_project(project_id)
    if active is not None:
        raise HTTPException(status_code=409, detail="An active AI investigation already exists for this project")

    saved_settings = await settings_store.get_for_user(LOCAL_USER_ID)
    provider = normalize_provider(
        data.provider
        or (saved_settings.provider if saved_settings else None)
        or settings.llm_provider
    )
    model = (
        data.model
        or (saved_settings.model if saved_settings else None)
        or settings.llm_model
    ).strip()
    if not provider:
        raise HTTPException(status_code=400, detail="AI Investigator provider is not configured")
    if not model:
        raise HTTPException(status_code=400, detail="AI Investigator model is not configured")

    run = AgentRun(
        project_id=project_id,
        user_id=LOCAL_USER_ID,
        status=AgentRunStatus.PENDING,
        scope=ScopeConfig(mode=data.scope.mode, entity_ids=data.scope.entity_ids).model_dump(mode="json"),
        prompt=data.prompt.strip(),
        provider=provider,
        model=model,
        config={
            "provider_service": LLM_PROVIDER_SERVICE_MAP.get(provider, provider),
            "auto_approve": bool(data.auto_approve),
        },
        budget=_default_budget(data.budget),
        usage=UsageInfo().model_dump(mode="json"),
        phase=AgentRunPhase.PLAN,
        plan=[],
        discoveries=[],
    )
    created = await run_store.create(run)
    await step_store.create(_plan_step(created.id))
    await audit_store.create(
        project_id,
        LOCAL_USER_ID,
        AuditLogCreate(
            action="agent.run_started",
            resource_type="agent_run",
            resource_id=str(created.id),
            details={
                "prompt": created.prompt,
                "scope": created.scope,
                "budget": created.budget,
            },
        ),
    )
    publish_agent_event(
        build_agent_event(
            event_type="agent_run_started",
            run=created,
        ),
    )
    return AgentRunRead.from_run(created)


@router.get("/settings", response_model=AgentSettingsRead)
async def get_agent_settings(
    _project: Project = Depends(require_project),
    settings_store: AgentSettingsStore = Depends(get_agent_settings_store),
    api_key_store: ApiKeyStore = Depends(get_api_key_store),
) -> AgentSettingsRead:
    return await _build_agent_settings_response(
        store=settings_store,
        api_key_store=api_key_store,
        user_id=LOCAL_USER_ID,
    )


@router.put("/settings", response_model=AgentSettingsRead)
async def save_agent_settings(
    data: AgentSettingsUpdate,
    _project: Project = Depends(require_project),
    settings_store: AgentSettingsStore = Depends(get_agent_settings_store),
    api_key_store: ApiKeyStore = Depends(get_api_key_store),
) -> AgentSettingsRead:
    provider = normalize_provider(data.provider)
    model = data.model.strip()
    if provider not in SUPPORTED_PROVIDERS:
        raise HTTPException(status_code=400, detail="Unsupported AI Investigator provider")
    if not model:
        raise HTTPException(status_code=400, detail="Model is required")
    await settings_store.save_for_user(LOCAL_USER_ID, provider, model)
    return await _build_agent_settings_response(
        store=settings_store,
        api_key_store=api_key_store,
        user_id=LOCAL_USER_ID,
    )


@router.get("/settings/models", response_model=AgentModelCatalog)
async def get_agent_provider_models(
    provider: str,
    _project: Project = Depends(require_project),
    api_key_store: ApiKeyStore = Depends(get_api_key_store),
):
    normalized = normalize_provider(provider)
    if normalized not in SUPPORTED_PROVIDERS:
        raise HTTPException(status_code=400, detail="Unsupported AI Investigator provider")
    service_name = provider_service_name(normalized)
    api_key = await api_key_store.get_key(LOCAL_USER_ID, service_name) if service_name else None
    return await list_provider_models(normalized, api_key)


@router.post("/settings/test", response_model=AgentSettingsTestResult)
async def test_agent_settings(
    data: AgentSettingsTestRequest,
    _project: Project = Depends(require_project),
    api_key_store: ApiKeyStore = Depends(get_api_key_store),
):
    provider = normalize_provider(data.provider)
    if provider not in SUPPORTED_PROVIDERS:
        raise HTTPException(status_code=400, detail="Unsupported AI Investigator provider")
    service_name = provider_service_name(provider)
    api_key = await api_key_store.get_key(LOCAL_USER_ID, service_name) if service_name else None
    return await test_provider_settings(provider, data.model, api_key)


@router.get("/memory", response_model=AgentProjectMemoryRead)
async def get_agent_project_memory(
    project_id: UUID,
    _project: Project = Depends(require_project),
    memory_store: AgentProjectMemoryStore = Depends(get_agent_project_memory_store),
) -> AgentProjectMemoryRead:
    return await memory_store.build_read_model(project_id)


@router.delete("/memory", status_code=204)
async def reset_agent_project_memory(
    project_id: UUID,
    _project: Project = Depends(require_project),
    memory_store: AgentProjectMemoryStore = Depends(get_agent_project_memory_store),
    audit_store: AuditLogStore = Depends(get_audit_log_store),
) -> None:
    await memory_store.reset_for_project(project_id)
    await audit_store.create(
        project_id,
        LOCAL_USER_ID,
        AuditLogCreate(
            action="agent.project_memory_reset",
            resource_type="agent_project_memory",
            resource_id=str(project_id),
            details={"project_id": str(project_id)},
        ),
    )


@router.get("/runs", response_model=list[AgentRunRead])
async def list_agent_runs(
    project_id: UUID,
    statuses: str | None = Query(default=None, description="Comma-separated run statuses"),
    limit: int = Query(200, ge=1, le=1000),
    _project: Project = Depends(require_project),
    run_store: AgentRunStore = Depends(get_agent_run_store),
) -> list[AgentRunRead]:
    parsed_statuses: list[AgentRunStatus] | None = None
    if statuses:
        parsed_statuses = []
        for item in statuses.split(","):
            raw = item.strip()
            if not raw:
                continue
            try:
                parsed_statuses.append(AgentRunStatus(raw))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"Invalid agent run status '{raw}'") from exc
    runs = await run_store.list_by_project(project_id, parsed_statuses, limit=limit)
    return [AgentRunRead.from_run(run) for run in runs]


@router.get("/runs/{run_id}", response_model=AgentRunRead)
async def get_agent_run(
    project_id: UUID,
    run_id: UUID,
    _project: Project = Depends(require_project),
    run_store: AgentRunStore = Depends(get_agent_run_store),
) -> AgentRunRead:
    """Run with its ordered ``plan`` (item statuses) and ``discoveries`` (created entities/edges)."""
    return AgentRunRead.from_run(await _load_run_or_404(project_id, run_id, run_store))


@router.get("/runs/{run_id}/steps", response_model=list[AgentStep])
async def list_agent_steps(
    project_id: UUID,
    run_id: UUID,
    _project: Project = Depends(require_project),
    run_store: AgentRunStore = Depends(get_agent_run_store),
    step_store: AgentStepStore = Depends(get_agent_step_store),
) -> list[AgentStep]:
    await _load_run_or_404(project_id, run_id, run_store)
    return await step_store.list_for_run(run_id)


@router.post("/runs/{run_id}/cancel", response_model=AgentRunRead)
async def cancel_agent_run(
    project_id: UUID,
    run_id: UUID,
    _project: Project = Depends(require_project),
    run_store: AgentRunStore = Depends(get_agent_run_store),
    step_store: AgentStepStore = Depends(get_agent_step_store),
    audit_store: AuditLogStore = Depends(get_audit_log_store),
) -> AgentRunRead:
    run = await _load_run_or_404(project_id, run_id, run_store)
    if run.status in (AgentRunStatus.COMPLETED, AgentRunStatus.FAILED, AgentRunStatus.CANCELLED):
        raise HTTPException(status_code=400, detail=f"Cannot cancel a {_enum_value(run.status)} run")

    now = datetime.now(timezone.utc)
    # Close every open step so the worker never picks this run up again.
    for step in await step_store.list_for_run(run.id):
        if step.status in (
            AgentStepStatus.PENDING,
            AgentStepStatus.APPROVED,
            AgentStepStatus.WAITING_APPROVAL,
            AgentStepStatus.RUNNING,
        ):
            step.status = AgentStepStatus.REJECTED
            step.completed_at = now
            step_store.session.add(step)
    skip_open_plan_items(run, "Run cancelled")
    run.status = AgentRunStatus.CANCELLED
    run.phase = AgentRunPhase.DONE
    run.completed_at = now
    updated = await run_store.save(run)
    await audit_store.create(
        project_id,
        LOCAL_USER_ID,
        AuditLogCreate(
            action="agent.run_cancelled",
            resource_type="agent_run",
            resource_id=str(updated.id),
            details={"run_id": str(updated.id)},
        ),
    )
    publish_agent_event(build_agent_event(event_type="agent_run_cancelled", run=updated))
    return AgentRunRead.from_run(updated)


@router.post("/runs/{run_id}/retry", response_model=AgentRunRead, status_code=201)
async def retry_agent_run(
    project_id: UUID,
    run_id: UUID,
    _project: Project = Depends(require_project),
    run_store: AgentRunStore = Depends(get_agent_run_store),
    step_store: AgentStepStore = Depends(get_agent_step_store),
    audit_store: AuditLogStore = Depends(get_audit_log_store),
) -> AgentRunRead:
    """Start a new run with the same goal; the planner sees what the previous run did."""
    source_run = await _load_run_or_404(project_id, run_id, run_store)
    if source_run.status not in (AgentRunStatus.FAILED, AgentRunStatus.COMPLETED, AgentRunStatus.CANCELLED):
        raise HTTPException(status_code=400, detail=f"Cannot retry a {_enum_value(source_run.status)} run")

    active = await run_store.get_active_for_project(project_id)
    if active is not None:
        raise HTTPException(status_code=409, detail="An active AI investigation already exists for this project")

    source_config = source_run.config or {}
    new_run = AgentRun(
        project_id=project_id,
        user_id=LOCAL_USER_ID,
        status=AgentRunStatus.PENDING,
        scope=source_run.scope,
        prompt=source_run.prompt,
        provider=source_run.provider,
        model=source_run.model,
        config={
            "provider_service": source_config.get(
                "provider_service", LLM_PROVIDER_SERVICE_MAP.get(source_run.provider, source_run.provider)
            ),
            "auto_approve": bool(source_config.get("auto_approve")),
            "resume_context": {
                "source_run_id": str(source_run.id),
                "source_status": _enum_value(source_run.status),
                "source_summary": source_run.summary or "",
                "source_error": source_run.error or "",
                "attempted_actions": _summarize_attempted_actions_for_retry(source_run),
            },
        },
        budget=dict(source_run.budget or {}),
        usage=UsageInfo().model_dump(mode="json"),
        phase=AgentRunPhase.PLAN,
        plan=[],
        discoveries=[],
    )
    created = await run_store.create(new_run)
    await step_store.create(_plan_step(created.id))
    await audit_store.create(
        project_id,
        LOCAL_USER_ID,
        AuditLogCreate(
            action="agent.run_retried",
            resource_type="agent_run",
            resource_id=str(created.id),
            details={
                "source_run_id": str(source_run.id),
                "new_run_id": str(created.id),
                "prompt": created.prompt,
                "scope": created.scope,
            },
        ),
    )
    publish_agent_event(build_agent_event(event_type="agent_run_started", run=created))
    return AgentRunRead.from_run(created)


@router.post("/runs/{run_id}/steps/{step_id}/approve", response_model=AgentStep)
async def approve_agent_step(
    project_id: UUID,
    run_id: UUID,
    step_id: UUID,
    _data: StepApprovalRequest,
    _project: Project = Depends(require_project),
    run_store: AgentRunStore = Depends(get_agent_run_store),
    step_store: AgentStepStore = Depends(get_agent_step_store),
    audit_store: AuditLogStore = Depends(get_audit_log_store),
) -> AgentStep:
    """Approve a waiting plan item; ``approve_all`` also approves every later item."""
    run = await _load_run_or_404(project_id, run_id, run_store)
    step = await _load_step_or_404(run.id, step_id, step_store)
    if step.status != AgentStepStatus.WAITING_APPROVAL:
        raise HTTPException(status_code=400, detail=f"Step is not waiting for approval: {_enum_value(step.status)}")

    approval_payload = dict(step.approval_payload or {})
    approval_payload["decision"] = "approved"
    if _data.note:
        approval_payload["note"] = _data.note
    step.approval_payload = approval_payload
    step.status = AgentStepStatus.APPROVED
    step.completed_at = datetime.now(timezone.utc)
    updated = await step_store.save(step)
    update_plan_item(run, approval_payload.get("plan_item_id"), status=PlanItemStatus.PENDING.value)
    record_approval_wait(run, approval_payload)
    if _data.approve_all:
        run.config = {**(run.config or {}), "auto_approve": True}
    if run.status == AgentRunStatus.PAUSED:
        run.status = AgentRunStatus.PENDING
    await run_store.save(run)
    await audit_store.create(
        project_id,
        LOCAL_USER_ID,
        AuditLogCreate(
            action="agent.approval_granted",
            resource_type="agent_step",
            resource_id=str(updated.id),
            details={"run_id": str(run.id), "step_id": str(updated.id), "approve_all": _data.approve_all},
        ),
    )
    publish_agent_event(build_agent_event(event_type="agent_approval_resolved", run=run, step=updated))
    return updated


@router.post("/runs/{run_id}/steps/{step_id}/reject", response_model=AgentStep)
async def reject_agent_step(
    project_id: UUID,
    run_id: UUID,
    step_id: UUID,
    _data: StepApprovalRequest,
    _project: Project = Depends(require_project),
    run_store: AgentRunStore = Depends(get_agent_run_store),
    step_store: AgentStepStore = Depends(get_agent_step_store),
    audit_store: AuditLogStore = Depends(get_audit_log_store),
) -> AgentStep:
    """Reject a waiting plan item: it is skipped and the run moves on to the next item."""
    run = await _load_run_or_404(project_id, run_id, run_store)
    step = await _load_step_or_404(run.id, step_id, step_store)
    if step.status != AgentStepStatus.WAITING_APPROVAL:
        raise HTTPException(status_code=400, detail=f"Step is not waiting for approval: {_enum_value(step.status)}")

    approval_payload = dict(step.approval_payload or {})
    approval_payload["decision"] = "rejected"
    if _data.note:
        approval_payload["note"] = _data.note
    step.approval_payload = approval_payload
    step.status = AgentStepStatus.REJECTED
    step.completed_at = datetime.now(timezone.utc)
    updated = await step_store.save(step)

    item_id = approval_payload.get("plan_item_id")
    record_approval_wait(run, approval_payload)
    if run.status != AgentRunStatus.CANCELLED:
        if item_id:
            update_plan_item(
                run,
                item_id,
                status=PlanItemStatus.SKIPPED.value,
                error="Rejected by the analyst" + (f": {_data.note}" if _data.note else ""),
                completed_at=datetime.now(timezone.utc),
            )
            run.status = AgentRunStatus.PENDING
            # Queue the next item (or the synthesis) so the run goes on.
            await schedule_next_step(run_store.session, run)
        else:  # legacy approval step without a plan item
            run.status = AgentRunStatus.PAUSED
            await run_store.save(run)
    await audit_store.create(
        project_id,
        LOCAL_USER_ID,
        AuditLogCreate(
            action="agent.approval_rejected",
            resource_type="agent_step",
            resource_id=str(updated.id),
            details={"run_id": str(run.id), "step_id": str(updated.id)},
        ),
    )
    publish_agent_event(build_agent_event(event_type="agent_approval_resolved", run=run, step=updated))
    return updated
