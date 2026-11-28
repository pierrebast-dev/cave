"""AI Investigator pipeline tests (docs/STEP5-SPEC.md): plan -> execute -> synthesis.

All LLM calls go through ScriptedLLMProvider, so no network or API key is needed.
"""
import os
import json
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient

os.environ["OGI_DB_PATH"] = ":memory:"
os.environ["OGI_USE_SQLITE"] = "true"
os.environ["OGI_API_KEY_ENCRYPTION_KEY"] = "k0f97udxEhQ4duzTQESsQNmjUG74U7SMiFd7LrD0WBE="

from ogi.agent.context import AgentContextBuilder
from ogi.agent.llm_provider import (
    LLMProvider,
    LlmPlan,
    LlmPlanItem,
    LlmSynthesis,
    ScriptedLLMProvider,
    TokenUsage,
    _parse_json_text,
)
from ogi.agent.models import AgentRun, AgentRunStatus, AgentStep, AgentStepStatus, AgentStepType, ScopeConfig
from ogi.agent.project_memory_store import AgentProjectMemoryStore
from ogi.agent.orchestrator import AgentOrchestrator
from ogi.agent.store import AgentStepStore
from ogi.agent.tools import ToolContext
from ogi.agent.tool_implementations import build_default_tool_registry
from ogi.config import settings
from ogi.db import database as db_module
from ogi.engine.transform_execution_service import TransformExecutionService
from ogi.engine.transform_engine import TransformEngine
from ogi.main import app
from ogi.store.audit_log_store import AuditLogStore


@pytest.fixture
async def client():
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        async with app.router.lifespan_context(app):
            yield c


async def _create_project(client: AsyncClient, name: str) -> UUID:
    response = await client.post("/api/v1/projects", json={"name": name})
    assert response.status_code == 201
    return UUID(response.json()["id"])


async def _create_entity(client: AsyncClient, project_id: UUID, type_: str, value: str) -> str:
    response = await client.post(f"/api/v1/projects/{project_id}/entities", json={"type": type_, "value": value})
    assert response.status_code == 201
    return response.json()["id"]


async def _start_agent_run(
    client: AsyncClient,
    project_id: UUID,
    prompt: str = "Investigate",
    *,
    auto_approve: bool = False,
    budget: dict | None = None,
) -> UUID:
    body: dict = {
        "prompt": prompt,
        "scope": {"mode": "all", "entity_ids": []},
        "provider": "openai",
        "model": "gpt-4.1-mini",
        "auto_approve": auto_approve,
    }
    if budget:
        body["budget"] = budget
    response = await client.post(f"/api/v1/projects/{project_id}/agent/start", json=body)
    assert response.status_code == 201, response.text
    return UUID(response.json()["id"])


async def _get_run(client: AsyncClient, project_id: UUID, run_id: UUID) -> dict:
    response = await client.get(f"/api/v1/projects/{project_id}/agent/runs/{run_id}")
    assert response.status_code == 200
    return response.json()


async def _steps(client: AsyncClient, project_id: UUID, run_id: UUID) -> list[dict]:
    response = await client.get(f"/api/v1/projects/{project_id}/agent/runs/{run_id}/steps")
    assert response.status_code == 200
    return response.json()


class _RecordingPublisher:
    """Stand-in for the in-process event bus publisher."""

    def __init__(self) -> None:
        self.messages: list[tuple[UUID, str]] = []

    def __call__(self, project_id: UUID, payload: str) -> None:
        self.messages.append((project_id, payload))

    def types(self) -> list[str]:
        return [json.loads(payload)["type"] for _project, payload in self.messages]


def _build_orchestrator(
    *,
    responses: list,
    worker_id: str,
    publisher: _RecordingPublisher | None = None,
) -> tuple[AgentOrchestrator, ScriptedLLMProvider]:
    assert db_module.async_session_maker is not None
    transform_engine = TransformEngine()
    transform_engine.auto_discover()
    execution_service = TransformExecutionService(
        transform_engine_getter=lambda: transform_engine,
        publisher=lambda *_args: None,
    )
    registry = build_default_tool_registry(
        transform_engine=transform_engine,
        transform_execution_service=execution_service,
    )
    scripted_provider = ScriptedLLMProvider(responses)

    async def llm_provider_factory(_session, _run) -> LLMProvider:
        return scripted_provider

    orchestrator = AgentOrchestrator(
        session_factory=db_module.async_session_maker,
        worker_id=worker_id,
        llm_provider_factory=llm_provider_factory,
        tool_registry=registry,
        context_builder=AgentContextBuilder(
            transform_lister=lambda entity: [t.name for t in transform_engine.list_for_entity(entity)],
        ),
        event_publisher=publisher or _RecordingPublisher(),
    )
    return orchestrator, scripted_provider


def _transform_item(entity_id: str, transform: str, title: str | None = None) -> LlmPlanItem:
    return LlmPlanItem(
        title=title or f"Run {transform}",
        tool_name="run_transform",
        transform_name=transform,
        entity_id=entity_id,
    )


# --------------------------------------------------------------------------- happy path


@pytest.mark.asyncio
async def test_pipeline_runs_plan_execute_synthesis_and_records_discoveries(client: AsyncClient):
    project_id = await _create_project(client, "PipelineHappyPath")
    email_id = await _create_entity(client, project_id, "EmailAddress", "analyst@example.com")
    run_id = await _start_agent_run(client, project_id, "Find the domain of the email.", auto_approve=True)

    started = await _get_run(client, project_id, run_id)
    assert started["phase"] == "plan"
    assert started["plan"] == [] and started["discoveries"] == []

    publisher = _RecordingPublisher()
    orchestrator, provider = _build_orchestrator(
        worker_id="worker-happy",
        publisher=publisher,
        responses=[
            LlmPlan(
                reasoning="Extract the domain from the email address.",
                items=[_transform_item(email_id, "email_to_domain", "Domain of analyst@example.com")],
                token_usage=TokenUsage(prompt_tokens=20, completion_tokens=10),
            ),
            LlmSynthesis(
                summary="The email belongs to the example.com domain.",
                token_usage=TokenUsage(prompt_tokens=15, completion_tokens=8),
            ),
        ],
    )
    processed = await orchestrator.run_until_idle()
    assert processed == 3  # plan, one item, synthesis

    run = await _get_run(client, project_id, run_id)
    assert run["status"] == "completed"
    assert run["phase"] == "done"
    assert run["summary"] == "The email belongs to the example.com domain."
    assert run["usage"]["llm_calls"] == 2
    assert run["usage"]["prompt_tokens"] == 35
    assert run["usage"]["transforms_run"] == 1

    [item] = run["plan"]
    assert item["status"] == "done"
    assert item["title"] == "Domain of analyst@example.com"
    assert item["transform_name"] == "email_to_domain"
    assert item["entity_value"] == "analyst@example.com"
    assert item["discovery_count"] >= 1
    assert item["started_at"] and item["completed_at"]

    entity_discoveries = [d for d in run["discoveries"] if d["kind"] == "entity"]
    domain = next(d for d in entity_discoveries if d["value"] == "example.com")
    assert domain["entity_type"] == "Domain"
    assert domain["plan_item_id"] == item["id"] and domain["plan_item_index"] == 0
    assert domain["produced_by"] == "email_to_domain"
    assert domain["confidence"] == "probable"
    # The discovered id is a real entity of the investigation.
    entity = await client.get(f"/api/v1/projects/{project_id}/entities/{domain['id']}")
    assert entity.status_code == 200 and entity.json()["value"] == "example.com"
    edge_discoveries = [d for d in run["discoveries"] if d["kind"] == "edge"]
    assert any(d["source_id"] == email_id and d["target_id"] == domain["id"] for d in edge_discoveries)

    steps = await _steps(client, project_id, run_id)
    assert [s["type"] for s in steps] == ["plan", "tool_call", "tool_result", "summary"]

    # Prompts: the planner sees entity ids and runnable transforms; synthesis sees discoveries.
    plan_prompt = "\n".join(m["content"] for m in provider.calls[0][1])
    assert email_id in plan_prompt and "email_to_domain" in plan_prompt
    synthesis_prompt = "\n".join(m["content"] for m in provider.calls[1][1])
    assert "example.com" in synthesis_prompt and "[done]" in synthesis_prompt

    events = publisher.types()
    assert events[0] == "agent_plan_ready"
    assert "agent_item_started" in events and "agent_item_completed" in events
    assert events[-1] == "agent_run_completed"


@pytest.mark.asyncio
async def test_rerunning_a_transform_does_not_report_existing_entities_as_discoveries(client: AsyncClient):
    project_id = await _create_project(client, "PipelineNoFalseDiscoveries")
    email_id = await _create_entity(client, project_id, "EmailAddress", "known@example.com")
    await _create_entity(client, project_id, "Domain", "example.com")  # already in the graph
    run_id = await _start_agent_run(client, project_id, "Domain again", auto_approve=True)

    orchestrator, _ = _build_orchestrator(
        worker_id="worker-no-false",
        responses=[LlmPlan(items=[_transform_item(email_id, "email_to_domain")]), LlmSynthesis(summary="ok")],
    )
    await orchestrator.run_until_idle()

    run = await _get_run(client, project_id, run_id)
    assert run["plan"][0]["status"] == "done"
    assert not any(d["kind"] == "entity" and d["value"] == "example.com" for d in run["discoveries"])
    assert run["plan"][0]["discovery_count"] == 0


# --------------------------------------------------------------------------- plan validation


@pytest.mark.asyncio
async def test_invalid_plan_items_are_kept_as_skipped(client: AsyncClient):
    project_id = await _create_project(client, "PipelineInvalidItems")
    email_id = await _create_entity(client, project_id, "EmailAddress", "skip@example.com")
    run_id = await _start_agent_run(client, project_id, "Validate the plan", auto_approve=True)

    orchestrator, _ = _build_orchestrator(
        worker_id="worker-invalid-items",
        responses=[
            LlmPlan(
                items=[
                    _transform_item(email_id, "youtube_channel_metadata", "Invented transform"),
                    _transform_item("00000000-0000-0000-0000-000000000001", "email_to_domain", "Unknown entity"),
                    LlmPlanItem(title="Read only", tool_name="list_entities"),
                    _transform_item(email_id, "email_to_domain", "Valid"),
                    _transform_item(email_id, "email_to_domain", "Duplicate"),
                ]
            ),
            LlmSynthesis(summary="Only the valid item ran."),
        ],
    )
    await orchestrator.run_until_idle()

    run = await _get_run(client, project_id, run_id)
    assert run["status"] == "completed"
    statuses = {item["title"]: (item["status"], item["error"] or "") for item in run["plan"]}
    assert statuses["Invented transform"][0] == "skipped"
    assert "cannot run on this entity" in statuses["Invented transform"][1]
    assert statuses["Unknown entity"][0] == "skipped"
    assert statuses["Read only"][0] == "skipped"
    assert statuses["Valid"][0] == "done"
    assert statuses["Duplicate"][0] == "skipped" and "duplicate" in statuses["Duplicate"][1]
    assert [item["index"] for item in run["plan"]] == list(range(5))


@pytest.mark.asyncio
async def test_plan_is_capped_by_max_transforms(client: AsyncClient):
    project_id = await _create_project(client, "PipelinePlanCap")
    ids = [await _create_entity(client, project_id, "EmailAddress", f"u{i}@cap{i}.example") for i in range(4)]
    run_id = await _start_agent_run(client, project_id, "Cap", auto_approve=True, budget={"max_transforms": 2})
    orchestrator, _ = _build_orchestrator(
        worker_id="worker-cap",
        responses=[LlmPlan(items=[_transform_item(i, "email_to_domain") for i in ids]), LlmSynthesis(summary="ok")],
    )
    await orchestrator.run_until_idle()
    run = await _get_run(client, project_id, run_id)
    assert len(run["plan"]) == 2
    assert all(item["status"] == "done" for item in run["plan"])


@pytest.mark.asyncio
async def test_empty_plan_goes_straight_to_synthesis(client: AsyncClient):
    project_id = await _create_project(client, "PipelineEmptyPlan")
    run_id = await _start_agent_run(client, project_id, "Nothing to do")
    orchestrator, _ = _build_orchestrator(
        worker_id="worker-empty",
        responses=[LlmPlan(reasoning="Nothing actionable."), LlmSynthesis(summary="")],
    )
    await orchestrator.run_until_idle()
    run = await _get_run(client, project_id, run_id)
    assert run["status"] == "completed"
    assert run["plan"] == []
    # Fallback summary when the LLM returns an empty synthesis.
    assert run["summary"].startswith("0 of 0 plan items completed")


@pytest.mark.asyncio
async def test_create_entity_plan_item_records_entity_and_edge(client: AsyncClient):
    project_id = await _create_project(client, "PipelineCreateEntity")
    person_id = await _create_entity(client, project_id, "Person", "Jean Martin")
    run_id = await _start_agent_run(client, project_id, "Add the employer", auto_approve=True)
    orchestrator, _ = _build_orchestrator(
        worker_id="worker-create",
        responses=[
            LlmPlan(
                items=[
                    LlmPlanItem(
                        title="Add employer Acme",
                        tool_name="create_entity",
                        params={
                            "type": "Organization",
                            "value": "Acme SA",
                            "link_to_entity_id": person_id,
                            "edge_label": "works_at",
                        },
                    )
                ]
            ),
            LlmSynthesis(summary="Added Acme SA."),
        ],
    )
    await orchestrator.run_until_idle()
    run = await _get_run(client, project_id, run_id)
    assert run["plan"][0]["status"] == "done"
    [entity] = [d for d in run["discoveries"] if d["kind"] == "entity"]
    [edge] = [d for d in run["discoveries"] if d["kind"] == "edge"]
    assert (entity["entity_type"], entity["value"]) == ("Organization", "Acme SA")
    assert edge["label"] == "works_at" and edge["source_id"] == person_id and edge["target_id"] == entity["id"]


# --------------------------------------------------------------------------- approvals


@pytest.mark.asyncio
async def test_approval_pauses_item_then_approve_runs_it(client: AsyncClient):
    project_id = await _create_project(client, "PipelineApproval")
    email_id = await _create_entity(client, project_id, "EmailAddress", "approve@example.com")
    run_id = await _start_agent_run(client, project_id, "Needs approval")
    orchestrator, _ = _build_orchestrator(
        worker_id="worker-approval",
        responses=[LlmPlan(items=[_transform_item(email_id, "email_to_domain")]), LlmSynthesis(summary="Done.")],
    )
    await orchestrator.run_until_idle()

    paused = await _get_run(client, project_id, run_id)
    assert paused["status"] == "paused"
    assert paused["phase"] == "execute"
    assert paused["plan"][0]["status"] == "waiting_approval"
    step_id = paused["plan"][0]["step_id"]
    step = next(s for s in await _steps(client, project_id, run_id) if s["id"] == step_id)
    assert step["status"] == "waiting_approval"
    assert step["approval_payload"]["plan_item_id"] == paused["plan"][0]["id"]
    assert await orchestrator.run_until_idle() == 0  # nothing claimable while paused

    approve = await client.post(
        f"/api/v1/projects/{project_id}/agent/runs/{run_id}/steps/{step_id}/approve", json={"note": "ok"}
    )
    assert approve.status_code == 200 and approve.json()["status"] == "approved"
    resumed = await _get_run(client, project_id, run_id)
    assert resumed["status"] == "pending" and resumed["plan"][0]["status"] == "pending"

    await orchestrator.run_until_idle()
    run = await _get_run(client, project_id, run_id)
    assert run["status"] == "completed"
    assert run["plan"][0]["status"] == "done"


@pytest.mark.asyncio
async def test_reject_skips_item_and_run_continues(client: AsyncClient):
    project_id = await _create_project(client, "PipelineReject")
    a = await _create_entity(client, project_id, "EmailAddress", "a@reject-a.example")
    b = await _create_entity(client, project_id, "EmailAddress", "b@reject-b.example")
    run_id = await _start_agent_run(client, project_id, "Reject the first")
    orchestrator, _ = _build_orchestrator(
        worker_id="worker-reject",
        responses=[
            LlmPlan(
                items=[_transform_item(a, "email_to_domain", "First"), _transform_item(b, "email_to_domain", "Second")]
            ),
            LlmSynthesis(summary="Second only."),
        ],
    )
    await orchestrator.run_until_idle()
    paused = await _get_run(client, project_id, run_id)
    first_step = paused["plan"][0]["step_id"]
    reject = await client.post(
        f"/api/v1/projects/{project_id}/agent/runs/{run_id}/steps/{first_step}/reject", json={"note": "not this one"}
    )
    assert reject.status_code == 200

    after_reject = await _get_run(client, project_id, run_id)
    assert after_reject["plan"][0]["status"] == "skipped"
    assert "not this one" in after_reject["plan"][0]["error"]
    await orchestrator.run_until_idle()

    # Second item now waits; approve_all lets the rest of the run go without prompts.
    waiting = await _get_run(client, project_id, run_id)
    assert waiting["plan"][1]["status"] == "waiting_approval"
    approve = await client.post(
        f"/api/v1/projects/{project_id}/agent/runs/{run_id}/steps/{waiting['plan'][1]['step_id']}/approve",
        json={"approve_all": True},
    )
    assert approve.status_code == 200
    await orchestrator.run_until_idle()
    run = await _get_run(client, project_id, run_id)
    assert run["status"] == "completed"
    assert run["config"]["auto_approve"] is True
    assert [i["status"] for i in run["plan"]] == ["skipped", "done"]
    assert {d["value"] for d in run["discoveries"] if d["kind"] == "entity"} == {"reject-b.example"}


# --------------------------------------------------------------------------- failures and budgets


@pytest.mark.asyncio
async def test_failing_item_is_marked_failed_and_run_still_synthesizes(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    project_id = await _create_project(client, "PipelineItemFailure")
    a = await _create_entity(client, project_id, "EmailAddress", "boom@fail.example")
    b = await _create_entity(client, project_id, "EmailAddress", "fine@fine.example")
    run_id = await _start_agent_run(client, project_id, "One fails", auto_approve=True)
    orchestrator, _ = _build_orchestrator(
        worker_id="worker-fail-item",
        responses=[
            LlmPlan(
                items=[_transform_item(a, "email_to_domain", "Boom"), _transform_item(b, "email_to_domain", "Fine")]
            ),
            LlmSynthesis(summary="One item failed."),
        ],
    )
    original = TransformExecutionService.execute_direct
    calls = {"n": 0}

    async def flaky(self, *, prepared, session):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("upstream service unavailable")
        return await original(self, prepared=prepared, session=session)

    monkeypatch.setattr(TransformExecutionService, "execute_direct", flaky)
    await orchestrator.run_until_idle()

    run = await _get_run(client, project_id, run_id)
    assert run["status"] == "completed"
    assert [i["status"] for i in run["plan"]] == ["failed", "done"]
    assert "upstream service unavailable" in run["plan"][0]["error"]
    assert run["summary"] == "One item failed."


@pytest.mark.asyncio
async def test_budget_exceeded_skips_remaining_items_and_synthesizes(client: AsyncClient):
    project_id = await _create_project(client, "PipelineBudget")
    a = await _create_entity(client, project_id, "EmailAddress", "x@budget-a.example")
    b = await _create_entity(client, project_id, "EmailAddress", "y@budget-b.example")
    run_id = await _start_agent_run(client, project_id, "Budget", auto_approve=True, budget={"max_steps": 2})
    orchestrator, _ = _build_orchestrator(
        worker_id="worker-budget",
        responses=[
            LlmPlan(items=[_transform_item(a, "email_to_domain"), _transform_item(b, "email_to_domain")]),
            LlmSynthesis(summary="Stopped by the budget."),
        ],
    )
    await orchestrator.run_until_idle()
    run = await _get_run(client, project_id, run_id)
    assert run["status"] == "completed"
    assert [i["status"] for i in run["plan"]] == ["done", "skipped"]
    assert "max_steps" in run["plan"][1]["error"]


@pytest.mark.asyncio
async def test_time_waiting_for_approval_does_not_count_against_the_runtime_budget(client: AsyncClient):
    project_id = await _create_project(client, "PipelineApprovalWait")
    email_id = await _create_entity(client, project_id, "EmailAddress", "wait@wait.example")
    run_id = await _start_agent_run(client, project_id, "Slow analyst", budget={"max_runtime_sec": 60})
    orchestrator, _ = _build_orchestrator(
        worker_id="worker-wait",
        responses=[LlmPlan(items=[_transform_item(email_id, "email_to_domain")]), LlmSynthesis(summary="ok")],
    )
    await orchestrator.run_until_idle()
    paused = await _get_run(client, project_id, run_id)
    step_id = paused["plan"][0]["step_id"]

    # Pretend the run was created and paused two hours ago (the analyst was away).
    two_hours_ago = datetime.now(timezone.utc) - timedelta(hours=2)
    assert db_module.async_session_maker is not None
    async with db_module.async_session_maker() as session:
        run = await session.get(AgentRun, run_id)
        step = await session.get(AgentStep, UUID(step_id))
        assert run is not None and step is not None
        run.created_at = two_hours_ago
        step.approval_payload = {**(step.approval_payload or {}), "waiting_since": two_hours_ago.isoformat()}
        session.add_all([run, step])
        await session.commit()

    approve = await client.post(f"/api/v1/projects/{project_id}/agent/runs/{run_id}/steps/{step_id}/approve", json={})
    assert approve.status_code == 200
    await orchestrator.run_until_idle()
    run = await _get_run(client, project_id, run_id)
    assert run["plan"][0]["status"] == "done", run["plan"][0]["error"]
    assert run["usage"]["paused_sec"] >= 7190


@pytest.mark.asyncio
async def test_llm_failure_in_plan_phase_fails_run(client: AsyncClient):
    project_id = await _create_project(client, "PipelinePlanFailure")
    run_id = await _start_agent_run(client, project_id, "LLM down")
    publisher = _RecordingPublisher()
    orchestrator, _ = _build_orchestrator(
        worker_id="worker-plan-fail",
        publisher=publisher,
        responses=[RuntimeError("OpenAI API error 401: invalid key")],
    )
    await orchestrator.run_until_idle()
    run = await _get_run(client, project_id, run_id)
    assert run["status"] == "failed"
    assert "401" in run["error"]
    assert publisher.types()[-1] == "agent_run_failed"
    steps = await _steps(client, project_id, run_id)
    assert steps[0]["type"] == "plan" and steps[0]["status"] == "failed"


@pytest.mark.asyncio
async def test_llm_failure_in_synthesis_fails_run_but_keeps_discoveries(client: AsyncClient):
    project_id = await _create_project(client, "PipelineSynthesisFailure")
    email_id = await _create_entity(client, project_id, "EmailAddress", "keep@keep.example")
    run_id = await _start_agent_run(client, project_id, "Synthesis fails", auto_approve=True)
    orchestrator, _ = _build_orchestrator(
        worker_id="worker-synth-fail",
        responses=[LlmPlan(items=[_transform_item(email_id, "email_to_domain")]), RuntimeError("timeout")],
    )
    await orchestrator.run_until_idle()
    run = await _get_run(client, project_id, run_id)
    assert run["status"] == "failed"
    assert run["plan"][0]["status"] == "done"
    assert any(d["value"] == "keep.example" for d in run["discoveries"])
    assert run["summary"].startswith("1 of 1 plan items completed")


@pytest.mark.asyncio
async def test_cancel_closes_open_steps_and_skips_items(client: AsyncClient):
    project_id = await _create_project(client, "PipelineCancel")
    email_id = await _create_entity(client, project_id, "EmailAddress", "c@cancel.example")
    run_id = await _start_agent_run(client, project_id, "Cancel me")
    orchestrator, _ = _build_orchestrator(
        worker_id="worker-cancel",
        responses=[LlmPlan(items=[_transform_item(email_id, "email_to_domain")])],
    )
    await orchestrator.run_until_idle()
    cancel = await client.post(f"/api/v1/projects/{project_id}/agent/runs/{run_id}/cancel")
    assert cancel.status_code == 200
    body = cancel.json()
    assert body["status"] == "cancelled" and body["phase"] == "done"
    assert body["plan"][0]["status"] == "skipped"
    assert await orchestrator.run_until_idle() == 0


@pytest.mark.asyncio
async def test_legacy_step_type_fails_run_cleanly(client: AsyncClient):
    project_id = await _create_project(client, "PipelineLegacyStep")
    run_id = await _start_agent_run(client, project_id, "Legacy")
    assert db_module.async_session_maker is not None
    async with db_module.async_session_maker() as session:
        for step in await AgentStepStore(session).list_for_run(run_id):
            step.type = AgentStepType.THINK
            session.add(step)
        await session.commit()
    orchestrator, _ = _build_orchestrator(worker_id="worker-legacy", responses=[])
    await orchestrator.run_until_idle()
    run = await _get_run(client, project_id, run_id)
    assert run["status"] == "failed"
    assert "Unsupported agent step type 'think'" in run["error"]


# --------------------------------------------------------------------------- worker mechanics


@pytest.mark.asyncio
async def test_agent_claim_next_step_is_exclusive(client: AsyncClient):
    project_id = await _create_project(client, "AgentClaimProject")
    run_id = await _start_agent_run(client, project_id)

    assert db_module.async_session_maker is not None
    async with db_module.async_session_maker() as session:
        steps = await AgentStepStore(session).list_for_run(run_id)
        step_id = steps[0].id

    async with db_module.async_session_maker() as session:
        first_claim = await AgentStepStore(session).claim_next_runnable_step("worker-a", stale_after_seconds=60)
    async with db_module.async_session_maker() as session:
        second_claim = await AgentStepStore(session).claim_next_runnable_step("worker-b", stale_after_seconds=60)
        claimed_step = await session.get(AgentStep, step_id)

    assert first_claim is not None and first_claim.id == step_id
    assert second_claim is None
    assert claimed_step is not None
    assert claimed_step.status == AgentStepStatus.RUNNING
    assert claimed_step.worker_id == "worker-a"


@pytest.mark.asyncio
async def test_agent_runtime_recovers_stale_claims_and_runs(client: AsyncClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "agent_claim_timeout_sec", 30)

    first_run_id = await _start_agent_run(client, await _create_project(client, "RecoveryOne"))
    second_run_id = await _start_agent_run(client, await _create_project(client, "RecoveryTwo"))
    third_run_id = await _start_agent_run(client, await _create_project(client, "RecoveryThree"))
    stale_time = datetime.now(timezone.utc) - timedelta(seconds=120)

    assert db_module.async_session_maker is not None
    async with db_module.async_session_maker() as session:
        for run_id in (first_run_id, second_run_id, third_run_id):
            for item in await AgentStepStore(session).list_for_run(run_id):
                item.status = AgentStepStatus.COMPLETED
                item.completed_at = datetime.now(timezone.utc)
                session.add(item)
        first_run = await session.get(AgentRun, first_run_id)
        second_run = await session.get(AgentRun, second_run_id)
        third_run = await session.get(AgentRun, third_run_id)
        assert first_run and second_run and third_run
        first_run.status = AgentRunStatus.RUNNING
        first_run.updated_at = stale_time
        second_run.status = AgentRunStatus.RUNNING
        second_run.updated_at = stale_time
        third_run.status = AgentRunStatus.PAUSED
        third_run.updated_at = stale_time
        session.add(
            AgentStep(
                run_id=first_run_id,
                step_number=2,
                type=AgentStepType.TOOL_CALL,
                tool_name="run_transform",
                status=AgentStepStatus.RUNNING,
                worker_id="stale-worker",
                claimed_at=stale_time,
            )
        )
        session.add_all([first_run, second_run, third_run])
        await session.commit()

    orchestrator, _ = _build_orchestrator(responses=[], worker_id="worker-recover")
    recovered_steps, recovered_runs = await orchestrator.recover_stale_state()
    assert (recovered_steps, recovered_runs) == (1, 1)

    async with db_module.async_session_maker() as session:
        first_run = await session.get(AgentRun, first_run_id)
        second_run = await session.get(AgentRun, second_run_id)
        third_run = await session.get(AgentRun, third_run_id)
    assert first_run is not None and first_run.status == AgentRunStatus.RUNNING
    assert second_run is not None and second_run.status == AgentRunStatus.FAILED
    assert third_run is not None and third_run.status == AgentRunStatus.PAUSED


@pytest.mark.asyncio
async def test_project_memory_is_updated_and_fed_to_the_next_plan(client: AsyncClient):
    project_id = await _create_project(client, "AgentProjectMemoryProject")
    email_id = await _create_entity(client, project_id, "EmailAddress", "mem@memory.example")
    await _start_agent_run(client, project_id, "Seed memory", auto_approve=True)
    orchestrator, provider = _build_orchestrator(
        worker_id="worker-memory",
        responses=[
            LlmPlan(items=[_transform_item(email_id, "email_to_domain")]),
            LlmSynthesis(summary="Identified the domain memory.example."),
            LlmPlan(items=[]),
            LlmSynthesis(summary="Nothing new."),
        ],
    )
    await orchestrator.run_until_idle()
    assert db_module.async_session_maker is not None
    async with db_module.async_session_maker() as session:
        memory = await AgentProjectMemoryStore(session).build_read_model(project_id)
    assert "memory.example" in memory.summary

    await _start_agent_run(client, project_id, "Second run")
    await orchestrator.run_until_idle()
    second_plan_prompt = "\n".join(m["content"] for m in provider.calls[2][1])
    assert "Project memory from prior AI Investigator activity" in second_plan_prompt
    assert "memory.example" in second_plan_prompt


@pytest.mark.asyncio
async def test_plan_prompt_includes_goal_focus_and_resume_context(client: AsyncClient):
    project_id = await _create_project(client, "AgentPromptContext")
    run_id = await _start_agent_run(client, project_id, "find more about the youtube account")
    assert db_module.async_session_maker is not None
    async with db_module.async_session_maker() as session:
        run = await session.get(AgentRun, run_id)
        assert run is not None
        run.config = {
            **dict(run.config or {}),
            "resume_context": {
                "source_run_id": "11111111-1111-1111-1111-111111111111",
                "source_status": "failed",
                "source_summary": "Previously found the YouTube profile URL.",
                "attempted_actions": ["run_transform url_to_links on https://youtube.com/@x [done]"],
            },
        }
        session.add(run)
        await session.commit()
        messages = await AgentContextBuilder().build_plan_messages(run=run, session=session, max_items=5)
    combined = "\n".join(m["content"] for m in messages)
    assert "Goal focus:" in combined and "youtube" in combined.lower()
    assert "Previously found the YouTube profile URL" in combined
    assert "url_to_links" in combined
    assert "at most 5 plan items" in combined


def test_parse_json_text_tolerates_code_fences():
    assert _parse_json_text('```json\n{"summary": "x"}\n```') == {"summary": "x"}
    assert _parse_json_text('Here: {"items": []} done') == {"items": []}
    with pytest.raises(RuntimeError):
        _parse_json_text("no json here")


# --------------------------------------------------------------------------- tools


@pytest.mark.asyncio
async def test_agent_create_entity_tool_creates_linked_entity_and_expands_selected_scope(client: AsyncClient):
    project_id = await _create_project(client, "AgentCreateEntityTool")
    created_entity = await client.post(
        f"/api/v1/projects/{project_id}/entities",
        json={
            "type": "SocialMedia",
            "value": "acidvegas@YouTube User",
            "properties": {"profile_url": "https://www.youtube.com/@acidvegas"},
        },
    )
    assert created_entity.status_code == 201
    source_entity_id = UUID(created_entity.json()["id"])

    start_response = await client.post(
        f"/api/v1/projects/{project_id}/agent/start",
        json={
            "prompt": "Materialize the profile URL as an entity.",
            "scope": {"mode": "selected", "entity_ids": [str(source_entity_id)]},
            "provider": "openai",
            "model": "gpt-4.1-mini",
        },
    )
    assert start_response.status_code == 201
    run_id = UUID(start_response.json()["id"])

    transform_engine = TransformEngine()
    transform_engine.auto_discover()
    registry = build_default_tool_registry(
        transform_engine=transform_engine,
        transform_execution_service=TransformExecutionService(transform_engine_getter=lambda: transform_engine),
    )
    create_tool = registry.get_tool("create_entity")
    run_tool = registry.get_tool("run_transform")
    assert create_tool is not None and create_tool.definition.requires_approval is True
    assert run_tool is not None and run_tool.definition.requires_approval is True

    assert db_module.async_session_maker is not None
    async with db_module.async_session_maker() as session:
        run = await session.get(AgentRun, run_id)
        assert run is not None
        ctx = ToolContext(
            project_id=project_id,
            user_id=run.user_id,
            run_id=run_id,
            scope=ScopeConfig.model_validate(run.scope),
            session=session,
        )
        result = await registry.execute(
            "create_entity",
            {
                "type": "URL",
                "value": "https://www.youtube.com/@acidvegas",
                "reason": "Profile URL discovered in entity properties",
                "source_property": "profile_url",
                "link_to_entity_id": str(source_entity_id),
                "edge_label": "profile_url",
            },
            ctx,
        )
        created_url_id = UUID(result.data["entity"]["id"])
        refreshed_run = await session.get(AgentRun, run_id)
        assert refreshed_run is not None
        assert str(created_url_id) in refreshed_run.scope["entity_ids"]
        audit_logs = await AuditLogStore(session).list_by_action("agent.entity_created")

    assert result.data["entity"]["type"] == "URL"
    assert result.data["edge"] is not None and result.data["edge"]["label"] == "profile_url"
    assert any(log.project_id == project_id and log.resource_id == str(created_url_id) for log in audit_logs)


@pytest.mark.asyncio
async def test_list_transforms_accepts_entity_value_and_returns_the_entity(client: AsyncClient):
    project_id = await _create_project(client, "AgentEntityValueProject")
    entity_id = await _create_entity(client, project_id, "IPAddress", "192.3.41.119")
    run_id = await _start_agent_run(client, project_id)
    transform_engine = TransformEngine()
    transform_engine.auto_discover()
    registry = build_default_tool_registry(
        transform_engine=transform_engine,
        transform_execution_service=TransformExecutionService(transform_engine_getter=lambda: transform_engine),
    )
    assert db_module.async_session_maker is not None
    async with db_module.async_session_maker() as session:
        run = await session.get(AgentRun, run_id)
        assert run is not None
        result = await registry.execute(
            "list_transforms",
            {"entity_value": "192.3.41.119"},
            ToolContext(
                project_id=project_id,
                user_id=run.user_id,
                run_id=run_id,
                scope=ScopeConfig(mode="all"),
                session=session,
            ),
        )
    assert result.data["entity"]["id"] == entity_id
    assert len(result.data["transforms"]) > 0


@pytest.mark.asyncio
async def test_execute_direct_publishes_transform_events_for_worker_path(client: AsyncClient):
    project_id = await _create_project(client, "AgentWorkerRealtimeProject")
    entity_id = UUID(await _create_entity(client, project_id, "EmailAddress", "events@example.com"))

    transform_engine = TransformEngine()
    transform_engine.auto_discover()
    publisher = _RecordingPublisher()
    execution_service = TransformExecutionService(
        transform_engine_getter=lambda: transform_engine,
        publisher=publisher,
    )

    assert db_module.async_session_maker is not None
    async with db_module.async_session_maker() as session:
        prepared = await execution_service.validate_and_prepare(
            transform_name="email_to_domain",
            entity_id=entity_id,
            project_id=project_id,
            user_id=UUID("00000000-0000-0000-0000-000000000000"),
            config_overrides={},
            session=session,
        )
        run, result = await execution_service.execute_direct(prepared=prepared, session=session)

    assert run.status.value == "completed"
    assert len(result["entities"]) > 0
    assert publisher.types() == ["job_submitted", "job_started", "job_completed"]
