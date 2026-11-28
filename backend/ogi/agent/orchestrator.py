"""AI Investigator: one explicit pipeline, plan -> execute -> synthesis (docs/STEP5-SPEC.md).

Work is persisted as ``agent_steps`` rows that an in-process worker claims one at
a time (``run_once``), so a crash or restart resumes where it stopped:

1. ``plan`` step     -> one LLM call returns an ordered plan; items are validated
                         (tool, entity in scope, transform runnable on it) and stored
                         on ``agent_runs.plan``. Invalid items are kept as ``skipped``.
2. ``tool_call`` step -> one per plan item, in order. Tools flagged
                         ``requires_approval`` pause the run until the analyst approves
                         (or rejects: the item is skipped and the run goes on). Entities
                         and edges the item created are appended to ``agent_runs.discoveries``.
                         A failing item is marked ``failed``; the run continues.
3. ``summary`` step  -> one LLM call writes the synthesis; the run completes.

Budgets (max_steps / max_transforms / max_runtime_sec) never kill a run mid-way:
remaining items are skipped and the run goes straight to synthesis.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlmodel import select

from ogi.agent.context import AgentContextBuilder
from ogi.agent.llm_provider import LLMProvider, LlmPlanItem, TokenUsage
from ogi.agent.models import (
    PLAN_ITEM_TOOLS,
    AgentEventMessage,
    AgentRun,
    AgentRunPhase,
    AgentRunStatus,
    AgentStep,
    AgentStepStatus,
    AgentStepType,
    PlanItemStatus,
    ScopeConfig,
)
from ogi.agent.project_memory_store import AgentProjectMemoryStore
from ogi.agent.store import AgentRunStore, AgentStepStore
from ogi.agent.tools import ToolContext, ToolRegistry
from ogi.config import settings
from ogi.models.edge import Edge
from ogi.models.entity import Entity
from ogi.store.edge_store import EdgeStore
from ogi.store.entity_store import EntityStore

logger = logging.getLogger("ogi.agent")

TERMINAL_ITEM_STATUSES = {PlanItemStatus.DONE.value, PlanItemStatus.FAILED.value, PlanItemStatus.SKIPPED.value}


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _enum_value(value: object) -> str:
    return value.value if hasattr(value, "value") else str(value)


EventPublisher = Callable[[UUID, str], None]


def publish_agent_event(
    message: AgentEventMessage,
    publisher: EventPublisher | None = None,
) -> None:
    """Publish an agent event on the in-process bus (same channel as transform events)."""
    if publisher is None:
        from ogi.events import publish as publisher
    publisher(message.project_id, message.model_dump_json())


def build_agent_event(
    *,
    event_type: str,
    run: AgentRun,
    step: AgentStep | None = None,
    summary: str | None = None,
) -> AgentEventMessage:
    return AgentEventMessage(
        type=event_type,
        project_id=run.project_id,
        run_id=run.id,
        step_id=None if step is None else step.id,
        status=_enum_value(run.status if step is None else step.status),
        summary=summary,
        timestamp=_now(),
    )


class BudgetExceededError(RuntimeError):
    pass


# --------------------------------------------------------------------------- plan helpers
# The plan is a JSON list on the run row. Always re-assign a new list so SQLAlchemy
# notices the change (plain JSON columns are not mutation-tracked).


def plan_item(run: AgentRun, item_id: str | None) -> dict[str, Any] | None:
    if not item_id:
        return None
    return next((item for item in run.plan or [] if item.get("id") == item_id), None)


def update_plan_item(run: AgentRun, item_id: str | None, **fields: Any) -> None:
    if not item_id:
        return
    updated = []
    for item in run.plan or []:
        if item.get("id") == item_id:
            item = {**item, **{k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in fields.items()}}
        updated.append(item)
    run.plan = updated
    run.updated_at = _now()


def skip_open_plan_items(run: AgentRun, reason: str) -> None:
    """Mark every not-yet-finished item as skipped (budget, cancel, failure)."""
    now = _now().isoformat()
    run.plan = [
        item
        if item.get("status") in TERMINAL_ITEM_STATUSES
        else {**item, "status": PlanItemStatus.SKIPPED.value, "error": reason, "completed_at": now}
        for item in run.plan or []
    ]
    run.updated_at = _now()


def record_approval_wait(run: AgentRun, approval_payload: dict[str, Any]) -> None:
    """Add the time a step waited for the analyst to ``usage.paused_sec`` (excluded from the runtime budget)."""
    since = approval_payload.get("waiting_since")
    if not since:
        return
    try:
        waited = (_now() - _as_utc(datetime.fromisoformat(str(since)))).total_seconds()
    except ValueError:
        return
    usage = dict(run.usage or {})
    usage["paused_sec"] = round(float(usage.get("paused_sec", 0)) + max(waited, 0.0), 1)
    run.usage = usage


async def schedule_next_step(session: AsyncSession, run: AgentRun) -> AgentStep:
    """Queue the step for the next pending plan item, or the synthesis step when none is left.

    Commits the run (with any pending plan changes) and the new step.
    """
    step_store = AgentStepStore(session)
    next_item = next(
        (item for item in run.plan or [] if item.get("status") == PlanItemStatus.PENDING.value),
        None,
    )
    if next_item is None:
        run.phase = AgentRunPhase.SYNTHESIS
        step = AgentStep(
            run_id=run.id,
            step_number=await step_store.next_step_number(run.id),
            type=AgentStepType.SUMMARY,
            status=AgentStepStatus.PENDING,
        )
    else:
        run.phase = AgentRunPhase.EXECUTE
        step = AgentStep(
            run_id=run.id,
            step_number=await step_store.next_step_number(run.id),
            type=AgentStepType.TOOL_CALL,
            tool_name=next_item["tool_name"],
            tool_input=dict(next_item.get("tool_params") or {}),
            status=AgentStepStatus.PENDING,
            approval_payload={"plan_item_id": next_item["id"], "title": next_item.get("title")},
        )
        update_plan_item(run, next_item["id"], step_id=str(step.id))
    run.updated_at = _now()
    session.add(run)
    session.add(step)
    await session.commit()
    await session.refresh(run)
    await session.refresh(step)
    return step


@dataclass
class OrchestratorIterationResult:
    claimed_step_id: UUID | None = None
    processed: bool = False


class AgentOrchestrator:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        worker_id: str,
        llm_provider_factory: Callable[[AsyncSession, AgentRun], Awaitable[LLMProvider]],
        tool_registry: ToolRegistry,
        context_builder: AgentContextBuilder,
        event_publisher: EventPublisher | None = None,
        claim_timeout_seconds: int | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._worker_id = worker_id
        self._llm_provider_factory = llm_provider_factory
        self._tool_registry = tool_registry
        self._context_builder = context_builder
        self._event_publisher = event_publisher
        self._claim_timeout_seconds = claim_timeout_seconds or settings.agent_claim_timeout_sec

    # ------------------------------------------------------------------ worker loop
    async def recover_stale_state(self) -> tuple[int, int]:
        async with self._session_factory() as session:
            recovered_steps = await AgentStepStore(session).recover_stale_claims(self._claim_timeout_seconds)
            recovered_runs = await AgentRunStore(session).recover_stale_runs(self._claim_timeout_seconds)
            return recovered_steps, recovered_runs

    async def run_once(self) -> OrchestratorIterationResult:
        async with self._session_factory() as session:
            claimed = await AgentStepStore(session).claim_next_runnable_step(
                self._worker_id,
                stale_after_seconds=self._claim_timeout_seconds,
            )
            if claimed is None:
                return OrchestratorIterationResult()
            step_id = claimed.id

        await self.process_step(step_id)
        return OrchestratorIterationResult(claimed_step_id=step_id, processed=True)

    async def run_until_idle(self, max_iterations: int = 100) -> int:
        """Process steps until nothing is claimable (tests / scripts). Returns steps processed."""
        processed = 0
        for _ in range(max_iterations):
            result = await self.run_once()
            if not result.processed:
                break
            processed += 1
        return processed

    async def process_step(self, step_id: UUID) -> None:
        async with self._session_factory() as session:
            step = await AgentStepStore(session).get(step_id)
            if step is None:
                return
            run = await AgentRunStore(session).get(step.run_id)
            if run is None:
                return
            if step.worker_id != self._worker_id or step.status != AgentStepStatus.RUNNING:
                return

            try:
                if run.status == AgentRunStatus.PENDING:
                    run.status = AgentRunStatus.RUNNING
                    run.updated_at = _now()
                    session.add(run)
                    await session.commit()
                    await session.refresh(run)

                if step.type == AgentStepType.PLAN:
                    await self._execute_plan_step(session, run, step)
                elif step.type == AgentStepType.TOOL_CALL:
                    await self._execute_item_step(session, run, step)
                elif step.type == AgentStepType.SUMMARY:
                    await self._execute_synthesis_step(session, run, step)
                else:
                    # Legacy ReAct step types (think, approval_request, ...) from old rows.
                    raise RuntimeError(f"Unsupported agent step type '{_enum_value(step.type)}'")
            except Exception as exc:
                logger.exception("Agent step %s failed", step_id)
                await self._safe_rollback(session, run, step)
                await self._fail_run(session, run, step, str(exc) or exc.__class__.__name__)

    # ------------------------------------------------------------------ phase 1: plan
    async def _execute_plan_step(self, session: AsyncSession, run: AgentRun, step: AgentStep) -> None:
        run.phase = AgentRunPhase.PLAN
        max_items = self._max_plan_items(run)
        messages = await self._context_builder.build_plan_messages(run=run, session=session, max_items=max_items)
        provider = await self._llm_provider_factory(session, run)
        llm_plan = await provider.plan(messages=messages)
        self._record_llm_usage(run, llm_plan.token_usage)

        plan: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw in llm_plan.items:
            item = await self._validate_plan_item(session, run, raw, index=len(plan), seen=seen)
            if item["status"] == PlanItemStatus.PENDING.value:
                pending_count = sum(1 for p in plan if p["status"] == PlanItemStatus.PENDING.value)
                if pending_count >= max_items:
                    break
            plan.append(item)

        run.plan = plan
        step.status = AgentStepStatus.COMPLETED
        step.completed_at = _now()
        step.llm_output = llm_plan.reasoning or None
        step.tool_output = {"items": len(plan)}
        step.token_usage = llm_plan.token_usage.model_dump(mode="json")
        self._increment_steps(run)
        session.add(step)
        await schedule_next_step(session, run)
        self._publish("agent_plan_ready", run, step, summary=f"Plan with {len(plan)} items")

    def _max_plan_items(self, run: AgentRun) -> int:
        limit = settings.agent_max_plan_items
        max_transforms = (run.budget or {}).get("max_transforms")
        if max_transforms:
            limit = min(limit, int(max_transforms))
        return max(1, limit)

    async def _validate_plan_item(
        self,
        session: AsyncSession,
        run: AgentRun,
        raw: LlmPlanItem,
        *,
        index: int,
        seen: set[str],
    ) -> dict[str, Any]:
        """Turn an LLM plan item into a stored item; invalid ones are kept as ``skipped``."""
        params: dict[str, Any] = {str(k): v for k, v in (raw.params or {}).items()}
        tool_name = (raw.tool_name or "run_transform").strip()
        item: dict[str, Any] = {
            "id": str(uuid4()),
            "index": index,
            "title": raw.title.strip() or tool_name,
            "tool_name": tool_name,
            "tool_params": {},
            "transform_name": (raw.transform_name or params.get("transform_name") or None),
            "entity_id": raw.entity_id or params.get("entity_id") or None,
            "entity_value": raw.entity_value or params.get("entity_value") or None,
            "status": PlanItemStatus.PENDING.value,
            "step_id": None,
            "summary": None,
            "error": None,
            "discovery_count": 0,
            "started_at": None,
            "completed_at": None,
        }

        def skip(reason: str) -> dict[str, Any]:
            return {**item, "status": PlanItemStatus.SKIPPED.value, "error": f"Invalid plan item: {reason}"}

        if tool_name not in PLAN_ITEM_TOOLS:
            return skip(f"tool '{tool_name}' is not allowed in a plan")
        tool = self._tool_registry.get_tool(tool_name)
        if tool is None:
            return skip(f"tool '{tool_name}' is not registered")

        if tool_name == "run_transform":
            if not item["transform_name"]:
                return skip("transform_name is missing")
            if not (item["entity_id"] or item["entity_value"]):
                return skip("entity_id or entity_value is missing")
            ctx = self._tool_context(session, run)
            target = {"entity_id": item["entity_id"]} if item["entity_id"] else {"entity_value": item["entity_value"]}
            try:
                listed = await self._tool_registry.execute("list_transforms", target, ctx)
            except HTTPException as exc:
                return skip(str(exc.detail))
            entity = (listed.data or {}).get("entity") or {}
            names = [t["name"] for t in (listed.data or {}).get("transforms", [])]
            if item["transform_name"] not in names:
                return skip(f"transform '{item['transform_name']}' cannot run on this entity")
            item["entity_id"] = entity.get("id") or item["entity_id"]
            item["entity_value"] = entity.get("value") or item["entity_value"]
            item["tool_params"] = {
                "entity_id": item["entity_id"],
                "transform_name": item["transform_name"],
                **({"config": params["config"]} if isinstance(params.get("config"), dict) else {}),
            }
            signature = f"run_transform:{item['entity_id']}:{item['transform_name']}"
        else:  # create_entity
            entity_type = str(params.get("type") or "").strip()
            value = str(params.get("value") or item["entity_value"] or "").strip()
            if not entity_type or not value:
                return skip("create_entity needs params.type and params.value")
            item["entity_value"] = value
            item["tool_params"] = {**params, "type": entity_type, "value": value}
            signature = f"create_entity:{entity_type}:{value.lower()}"

        if signature in seen:
            return skip("duplicate of an earlier item")
        seen.add(signature)
        return item

    # ------------------------------------------------------------------ phase 2: execute
    async def _execute_item_step(self, session: AsyncSession, run: AgentRun, step: AgentStep) -> None:
        payload = dict(step.approval_payload or {})
        item_id = payload.get("plan_item_id")
        item = plan_item(run, item_id)
        tool = self._tool_registry.get_tool(step.tool_name or "")
        if tool is None:
            raise RuntimeError(f"Unknown tool '{step.tool_name}'")

        try:
            self._enforce_budgets(run, step)
        except BudgetExceededError as exc:
            step.status = AgentStepStatus.COMPLETED
            step.completed_at = _now()
            step.llm_output = str(exc)
            skip_open_plan_items(run, str(exc))
            session.add(step)
            await schedule_next_step(session, run)
            self._publish("agent_budget_exceeded", run, step, summary=str(exc))
            return

        needs_approval = tool.definition.requires_approval and not (run.config or {}).get("auto_approve")
        if needs_approval and payload.get("decision") != "approved":
            step.status = AgentStepStatus.WAITING_APPROVAL
            step.worker_id = None
            step.claimed_at = None
            step.approval_payload = {
                **payload,
                "tool_name": step.tool_name,
                "tool_input": step.tool_input or {},
                "requires_approval": True,
                "waiting_since": _now().isoformat(),
            }
            update_plan_item(run, item_id, status=PlanItemStatus.WAITING_APPROVAL.value)
            run.status = AgentRunStatus.PAUSED
            run.updated_at = _now()
            session.add(run)
            session.add(step)
            await session.commit()
            self._publish("agent_approval_requested", run, step)
            return

        started_at = _now()
        update_plan_item(run, item_id, status=PlanItemStatus.RUNNING.value, started_at=started_at, error=None)
        session.add(run)
        await session.commit()
        await session.refresh(run)
        # Snapshot of existing ids: whatever is not in it after the tool ran was created by this item.
        before_ids = await self._graph_ids(session, run.project_id)
        self._publish("agent_item_started", run, step, summary=(item or {}).get("title"))

        try:
            result = await self._tool_registry.execute(
                step.tool_name or "", step.tool_input or {}, self._tool_context(session, run)
            )
        except Exception as exc:  # one failed item never stops the run
            detail = exc.detail if isinstance(exc, HTTPException) else (str(exc) or exc.__class__.__name__)
            logger.info("Plan item %s failed: %s", item_id, detail)
            await self._safe_rollback(session, run, step)
            update_plan_item(run, item_id, status=PlanItemStatus.FAILED.value, error=str(detail), completed_at=_now())
            step.status = AgentStepStatus.FAILED
            step.completed_at = _now()
            step.tool_output = {"success": False, "summary": str(detail), "data": {"error": str(detail)}}
            self._increment_steps(run, transform=step.tool_name == "run_transform")
            session.add(step)
            await schedule_next_step(session, run)
            self._publish("agent_item_failed", run, step, summary=str(detail))
            return

        discoveries = await self._collect_discoveries(session, run, step, result.data, item, before_ids)
        run.discoveries = [*(run.discoveries or []), *discoveries]
        update_plan_item(
            run,
            item_id,
            status=PlanItemStatus.DONE.value,
            summary=result.summary,
            discovery_count=sum(1 for d in discoveries if d["kind"] == "entity"),
            completed_at=_now(),
        )
        step.status = AgentStepStatus.COMPLETED
        step.completed_at = _now()
        self._increment_steps(run, transform=step.tool_name == "run_transform")
        session.add(step)
        session.add(
            AgentStep(
                run_id=run.id,
                step_number=await AgentStepStore(session).next_step_number(run.id),
                type=AgentStepType.TOOL_RESULT,
                tool_name=step.tool_name,
                tool_input=step.tool_input,
                tool_output=result.model_dump(mode="json"),
                approval_payload={"plan_item_id": item_id},
                status=AgentStepStatus.COMPLETED,
                completed_at=_now(),
            )
        )
        await schedule_next_step(session, run)
        self._publish("agent_item_completed", run, step, summary=result.summary)

    @staticmethod
    async def _graph_ids(session: AsyncSession, project_id: UUID) -> set[str]:
        """Ids of every entity and edge of the investigation (one cheap id-only query each)."""
        entity_ids = await session.execute(select(Entity.id).where(Entity.project_id == project_id))
        edge_ids = await session.execute(select(Edge.id).where(Edge.project_id == project_id))
        return {str(i) for i in entity_ids.scalars()} | {str(i) for i in edge_ids.scalars()}

    async def _collect_discoveries(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        data: dict[str, Any],
        item: dict[str, Any] | None,
        before_ids: set[str],
    ) -> list[dict[str, Any]]:
        """Entities/edges the item *created* (upserts of pre-existing rows are not discoveries)."""
        known = {d.get("id") for d in run.discoveries or []} | before_ids
        entity_store = EntityStore(session)
        edge_store = EdgeStore(session)
        produced_by = (item or {}).get("transform_name") or step.tool_name
        base = {
            "plan_item_id": (item or {}).get("id"),
            "plan_item_index": (item or {}).get("index"),
            "produced_by": produced_by,
        }
        entity_ids: list[str] = []
        edge_refs: list[tuple[str, str, str]] = []
        if step.tool_name == "run_transform":
            payload = data.get("result") if isinstance(data.get("result"), dict) else {}
            entity_ids = [str(e.get("id")) for e in payload.get("entities") or [] if isinstance(e, dict) and e.get("id")]
            edge_refs = [
                (str(e.get("source_id")), str(e.get("target_id")), str(e.get("label") or ""))
                for e in payload.get("edges") or []
                if isinstance(e, dict) and e.get("source_id") and e.get("target_id")
            ]
        elif step.tool_name == "create_entity":
            if isinstance(data.get("entity"), dict):
                entity_ids = [str(data["entity"]["id"])]
            if isinstance(data.get("edge"), dict):
                edge = data["edge"]
                edge_refs = [(str(edge["source_id"]), str(edge["target_id"]), str(edge.get("label") or ""))]

        found: list[dict[str, Any]] = []
        for raw_id in dict.fromkeys(entity_ids):
            if raw_id in known:
                continue
            entity = await entity_store.get(UUID(raw_id))
            if entity is None or entity.project_id != run.project_id:
                continue
            known.add(raw_id)
            found.append(
                {
                    **base,
                    "kind": "entity",
                    "id": raw_id,
                    "entity_type": _enum_value(entity.type),
                    "value": entity.value,
                    "confidence": _enum_value(entity.confidence) if entity.confidence else None,
                    "created_at": _as_utc(entity.created_at).isoformat(),
                }
            )
        for source_id, target_id, label in dict.fromkeys(edge_refs):
            try:
                edge = await edge_store.find_existing(run.project_id, UUID(source_id), UUID(target_id), label)
            except ValueError:
                continue
            if edge is None or str(edge.id) in known:
                continue
            known.add(str(edge.id))
            found.append(
                {
                    **base,
                    "kind": "edge",
                    "id": str(edge.id),
                    "source_id": source_id,
                    "target_id": target_id,
                    "label": label,
                    "confidence": _enum_value(edge.confidence) if edge.confidence else None,
                    "created_at": _as_utc(edge.created_at).isoformat(),
                }
            )
        return found

    def _enforce_budgets(self, run: AgentRun, step: AgentStep) -> None:
        budget = run.budget or {}
        usage = run.usage or {}

        max_steps = budget.get("max_steps")
        if max_steps is not None and int(usage.get("steps_used", 0)) >= int(max_steps):
            raise BudgetExceededError("AI Investigator max_steps budget exceeded")

        max_runtime_sec = budget.get("max_runtime_sec")
        if max_runtime_sec is not None:
            # Time spent waiting for the analyst's approval does not count.
            elapsed = (_now() - _as_utc(run.created_at)).total_seconds() - float(usage.get("paused_sec", 0))
            if elapsed >= int(max_runtime_sec):
                raise BudgetExceededError("AI Investigator max_runtime_sec budget exceeded")

        max_transforms = budget.get("max_transforms")
        if (
            max_transforms is not None
            and step.tool_name == "run_transform"
            and int(usage.get("transforms_run", 0)) >= int(max_transforms)
        ):
            raise BudgetExceededError("AI Investigator max_transforms budget exceeded")

    # ------------------------------------------------------------------ phase 3: synthesis
    async def _execute_synthesis_step(self, session: AsyncSession, run: AgentRun, step: AgentStep) -> None:
        run.phase = AgentRunPhase.SYNTHESIS
        provider = await self._llm_provider_factory(session, run)
        synthesis = await provider.synthesize(messages=self._context_builder.build_synthesis_messages(run=run))
        self._record_llm_usage(run, synthesis.token_usage)
        summary = synthesis.summary or self._fallback_summary(run)

        now = _now()
        step.status = AgentStepStatus.COMPLETED
        step.completed_at = now
        step.llm_output = summary
        step.token_usage = synthesis.token_usage.model_dump(mode="json")
        run.status = AgentRunStatus.COMPLETED
        run.phase = AgentRunPhase.DONE
        run.summary = summary
        run.completed_at = now
        self._increment_steps(run)
        session.add(step)
        session.add(run)
        await session.commit()
        await session.refresh(run)
        await session.refresh(step)
        await self._sync_project_memory(session, run)
        self._publish("agent_run_completed", run, step, summary=summary)

    @staticmethod
    def _fallback_summary(run: AgentRun) -> str:
        done = sum(1 for i in run.plan or [] if i.get("status") == PlanItemStatus.DONE.value)
        entities = sum(1 for d in run.discoveries or [] if d.get("kind") == "entity")
        noun = "entity" if entities == 1 else "entities"
        return f"{done} of {len(run.plan or [])} plan items completed; {entities} new {noun} discovered."

    # ------------------------------------------------------------------ shared helpers
    def _tool_context(self, session: AsyncSession, run: AgentRun) -> ToolContext:
        return ToolContext(
            project_id=run.project_id,
            user_id=run.user_id,
            run_id=run.id,
            scope=ScopeConfig.model_validate(run.scope or {"mode": "all"}),
            session=session,
        )

    @staticmethod
    async def _safe_rollback(session: AsyncSession, run: AgentRun, step: AgentStep) -> None:
        """Rollback expires loaded rows: reload them so they can be updated again."""
        try:
            await session.rollback()
            await session.refresh(run)
            await session.refresh(step)
        except Exception:
            logger.exception("Agent session recovery failed")

    async def _fail_run(self, session: AsyncSession, run: AgentRun, step: AgentStep, error_message: str) -> None:
        now = _now()
        step.status = AgentStepStatus.FAILED
        step.completed_at = now
        run.status = AgentRunStatus.FAILED
        run.error = error_message
        run.completed_at = now
        skip_open_plan_items(run, "Run failed")
        if not run.summary and run.discoveries:
            run.summary = self._fallback_summary(run)
        session.add(step)
        session.add(run)
        await session.commit()
        await session.refresh(run)
        await session.refresh(step)
        await self._sync_project_memory(session, run)
        self._publish("agent_run_failed", run, step, summary=error_message)

    async def _sync_project_memory(self, session: AsyncSession, run: AgentRun) -> None:
        steps = await AgentStepStore(session).list_for_run(run.id)
        await AgentProjectMemoryStore(session).update_from_run(run, steps)

    @staticmethod
    def _increment_steps(run: AgentRun, *, transform: bool = False) -> None:
        usage = dict(run.usage or {})
        usage["steps_used"] = int(usage.get("steps_used", 0)) + 1
        if transform:
            usage["transforms_run"] = int(usage.get("transforms_run", 0)) + 1
        run.usage = usage
        run.updated_at = _now()

    @staticmethod
    def _record_llm_usage(run: AgentRun, token_usage: TokenUsage) -> None:
        usage = dict(run.usage or {})
        usage["llm_calls"] = int(usage.get("llm_calls", 0)) + 1
        usage["prompt_tokens"] = int(usage.get("prompt_tokens", 0)) + int(token_usage.prompt_tokens)
        usage["completion_tokens"] = int(usage.get("completion_tokens", 0)) + int(token_usage.completion_tokens)
        run.usage = usage
        run.updated_at = _now()

    def _publish(self, event_type: str, run: AgentRun, step: AgentStep | None, summary: str | None = None) -> None:
        publish_agent_event(
            publisher=self._event_publisher,
            message=build_agent_event(event_type=event_type, run=run, step=step, summary=summary),
        )


async def poll_orchestrator(
    *,
    orchestrator_factory: Callable[[], AgentOrchestrator],
    stop_event: asyncio.Event | None = None,
) -> None:
    stop_event = stop_event or asyncio.Event()
    orchestrator = orchestrator_factory()
    try:
        await orchestrator.recover_stale_state()
    except Exception:
        logger.exception("AI Investigator worker failed to recover stale state")

    while not stop_event.is_set():
        try:
            result = await orchestrator.run_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("AI Investigator worker iteration failed")
            await asyncio.sleep(settings.agent_worker_poll_interval_sec)
            continue

        if not result.processed:
            await asyncio.sleep(settings.agent_worker_poll_interval_sec)
