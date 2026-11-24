"""In-process job runner, event bus and LLM provider wiring (replacements for Redis/RQ)."""
import os

os.environ["OGI_DB_PATH"] = ":memory:"
os.environ["OGI_USE_SQLITE"] = "true"

import asyncio
import json
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from ogi.agent.llm_provider import (
    OpenAICompatibleLLMProvider,
    build_llm_provider_for_run,
    normalize_provider,
    provider_requires_api_key,
    provider_service_name,
)
from ogi.agent.models import AgentRun
from ogi.api.dependencies import get_transform_engine
from ogi.config import settings
from ogi.engine.job_runner import get_job_runner
from ogi.events import EventBus, event_bus
from ogi.main import app
from ogi.models import Edge, Entity, EntityType, TransformResult
from ogi.transforms.base import BaseTransform, TransformConfig


@pytest.fixture
async def client():
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        async with app.router.lifespan_context(app):
            yield c


class _InstantTransform(BaseTransform):
    """Deterministic, offline transform: Domain -> one subdomain + edge."""

    name = "test_instant"
    display_name = "Test Instant"
    description = "offline test transform"
    input_types = [EntityType.DOMAIN]
    output_types = [EntityType.SUBDOMAIN]
    category = "Test"

    async def run(self, entity: Entity, config: TransformConfig) -> TransformResult:
        child = Entity(type=EntityType.SUBDOMAIN, value=f"www.{entity.value}", source=self.name)
        edge = Edge(source_id=entity.id, target_id=child.id, label="has subdomain", source_transform=self.name)
        return TransformResult(entities=[child], edges=[edge], messages=["ok"])


class _BlockingTransform(BaseTransform):
    """Blocks until cancelled so the cancel path can be exercised."""

    name = "test_blocking"
    display_name = "Test Blocking"
    description = "never finishes on its own"
    input_types = [EntityType.DOMAIN]
    output_types = [EntityType.DOMAIN]
    category = "Test"

    started: asyncio.Event | None = None

    async def run(self, entity: Entity, config: TransformConfig) -> TransformResult:
        if self.started is not None:
            self.started.set()
        await asyncio.sleep(3600)
        return TransformResult()


async def _project_with_domain(client: AsyncClient, name: str) -> tuple[str, str]:
    pid = (await client.post("/api/v1/projects", json={"name": name})).json()["id"]
    eid = (
        await client.post(
            f"/api/v1/projects/{pid}/entities", json={"type": "Domain", "value": "example.com"}
        )
    ).json()["id"]
    return pid, eid


async def _drain(queue: asyncio.Queue[str]) -> list[dict]:
    items: list[dict] = []
    while not queue.empty():
        items.append(json.loads(queue.get_nowait()))
    return items


# ---------------------------------------------------------------------------
# Event bus
# ---------------------------------------------------------------------------


async def test_event_bus_delivers_only_to_project_subscribers():
    bus = EventBus()
    project_a, project_b = uuid4(), uuid4()
    qa1 = bus.subscribe(project_a)
    qa2 = bus.subscribe(project_a)
    qb = bus.subscribe(project_b)
    received: list[str] = []
    bus.add_callback(project_a, received.append)

    bus.publish(project_a, '{"type": "job_started"}')
    bus.publish(str(project_b), '{"type": "job_failed"}')

    assert qa1.get_nowait() == '{"type": "job_started"}'
    assert qa2.get_nowait() == '{"type": "job_started"}'
    assert qb.get_nowait() == '{"type": "job_failed"}'
    assert received == ['{"type": "job_started"}']
    assert qa1.empty() and qb.empty()

    bus.unsubscribe(project_a, qa1)
    bus.remove_callback(project_a, received.append)
    bus.publish(project_a, "x")
    assert qa1.empty()
    assert qa2.get_nowait() == "x"
    assert bus.subscriber_count(project_a) == 1


async def test_event_bus_drops_oldest_when_subscriber_is_full():
    bus = EventBus(max_queue_size=2)
    pid = uuid4()
    q = bus.subscribe(pid)
    for i in range(3):
        bus.publish(pid, str(i))
    assert [q.get_nowait(), q.get_nowait()] == ["1", "2"]


def test_websocket_receives_events_published_on_bus():
    with TestClient(app) as sync_client:
        project = sync_client.post("/api/v1/projects", json={"name": "WS bus"}).json()
        other = sync_client.post("/api/v1/projects", json={"name": "WS bus other"}).json()
        with sync_client.websocket_connect(f"/api/v1/ws/transforms/{project['id']}") as ws:
            # The forwarder subscribes asynchronously; a ping round-trip guarantees it is live.
            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}
            sync_client.portal.call(event_bus.publish, UUID(other["id"]), '{"type": "other"}')
            sync_client.portal.call(event_bus.publish, UUID(project["id"]), '{"type": "job_started"}')
            assert ws.receive_json() == {"type": "job_started"}


# ---------------------------------------------------------------------------
# Job runner
# ---------------------------------------------------------------------------


async def test_job_runner_executes_transform_in_background_and_publishes_completed(client: AsyncClient):
    engine = get_transform_engine()
    engine.register(_InstantTransform())
    try:
        pid, eid = await _project_with_domain(client, "JobRunnerProject")
        queue = event_bus.subscribe(UUID(pid))
        try:
            resp = await client.post(
                "/api/v1/transforms/test_instant/run",
                json={"entity_id": eid, "project_id": pid, "config": {"settings": {}}},
            )
            assert resp.status_code == 200
            run = resp.json()
            assert run["status"] == "pending"

            await get_job_runner().wait(UUID(run["id"]), timeout=10)

            events = await _drain(queue)
        finally:
            event_bus.unsubscribe(UUID(pid), queue)

        assert [e["type"] for e in events] == ["job_submitted", "job_started", "job_completed"]
        completed = events[-1]
        assert completed["job_id"] == run["id"]
        assert completed["result"]["entities"][0]["value"] == "www.example.com"

        stored = (await client.get(f"/api/v1/transforms/runs/{run['id']}")).json()
        assert stored["status"] == "completed"

        graph = (await client.get(f"/api/v1/projects/{pid}/graph")).json()
        values = {e["value"] for e in graph["entities"]}
        assert {"example.com", "www.example.com"} <= values
        assert len(graph["edges"]) == 1
    finally:
        engine.unregister("test_instant")


async def test_job_runner_cancel_marks_run_cancelled_and_publishes_event(client: AsyncClient):
    engine = get_transform_engine()
    blocking = _BlockingTransform()
    blocking.started = asyncio.Event()
    engine.register(blocking)
    try:
        pid, eid = await _project_with_domain(client, "JobCancelProject")
        queue = event_bus.subscribe(UUID(pid))
        try:
            resp = await client.post(
                "/api/v1/transforms/test_blocking/run",
                json={"entity_id": eid, "project_id": pid, "config": {"settings": {}}},
            )
            run_id = resp.json()["id"]
            await asyncio.wait_for(blocking.started.wait(), timeout=10)
            assert get_job_runner().is_tracked(UUID(run_id))

            resp = await client.post(f"/api/v1/transforms/runs/{run_id}/cancel")
            assert resp.status_code == 200
            assert resp.json() == {"status": "cancelled", "run_id": run_id}

            events = await _drain(queue)
        finally:
            event_bus.unsubscribe(UUID(pid), queue)

        assert [e["type"] for e in events] == ["job_submitted", "job_started", "job_cancelled"]
        assert not get_job_runner().is_tracked(UUID(run_id))
        stored = (await client.get(f"/api/v1/transforms/runs/{run_id}")).json()
        assert stored["status"] == "cancelled"

        # Cancelling a finished run is rejected.
        again = await client.post(f"/api/v1/transforms/runs/{run_id}/cancel")
        assert again.status_code == 400
    finally:
        engine.unregister("test_blocking")


async def test_job_runner_marks_failed_on_timeout(client: AsyncClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "transform_timeout", 0.05)
    engine = get_transform_engine()
    engine.register(_BlockingTransform())
    try:
        pid, eid = await _project_with_domain(client, "JobTimeoutProject")
        resp = await client.post(
            "/api/v1/transforms/test_blocking/run",
            json={"entity_id": eid, "project_id": pid, "config": {"settings": {}}},
        )
        run_id = resp.json()["id"]
        await get_job_runner().wait(UUID(run_id), timeout=10)
        stored = (await client.get(f"/api/v1/transforms/runs/{run_id}")).json()
        assert stored["status"] == "failed"
        assert "timed out" in stored["error"]
    finally:
        engine.unregister("test_blocking")


async def test_job_runner_bounds_concurrency(client: AsyncClient):
    from ogi.engine import job_runner as job_runner_module

    runner = job_runner_module.reset_job_runner(job_runner_module.JobRunner(max_concurrent=1))
    engine = get_transform_engine()
    blocking = _BlockingTransform()
    blocking.started = asyncio.Event()
    engine.register(blocking)
    try:
        pid, eid = await _project_with_domain(client, "JobConcurrencyProject")
        body = {"entity_id": eid, "project_id": pid, "config": {"settings": {}}}
        first = (await client.post("/api/v1/transforms/test_blocking/run", json=body)).json()
        second = (await client.post("/api/v1/transforms/test_blocking/run", json=body)).json()
        await asyncio.wait_for(blocking.started.wait(), timeout=10)
        await asyncio.sleep(0.05)

        statuses = {
            r["id"]: (await client.get(f"/api/v1/transforms/runs/{r['id']}")).json()["status"]
            for r in (first, second)
        }
        assert sorted(statuses.values()) == ["pending", "running"]
        await runner.cancel(UUID(first["id"]))
        await runner.cancel(UUID(second["id"]))
    finally:
        engine.unregister("test_blocking")


# ---------------------------------------------------------------------------
# LLM providers
# ---------------------------------------------------------------------------


async def test_ollama_provider_maps_to_openai_compatible_without_key(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "ollama_base_url", "http://127.0.0.1:11434/v1/")
    assert normalize_provider("Ollama") == "ollama"
    assert provider_service_name("ollama") == ""
    assert provider_requires_api_key("ollama") is False
    assert provider_requires_api_key("openai") is True

    run = AgentRun(
        project_id=uuid4(),
        user_id=uuid4(),
        prompt="p",
        provider="ollama",
        model="llama3.1",
        scope={},
        budget={},
        usage={},
    )
    # No session needed: ollama never looks up a stored API key.
    provider = await build_llm_provider_for_run(session=None, run=run)  # type: ignore[arg-type]
    assert isinstance(provider, OpenAICompatibleLLMProvider)
    assert provider.base_url == "http://127.0.0.1:11434/v1/chat/completions"


async def test_ollama_default_base_url():
    assert settings.ollama_base_url == "http://localhost:11434/v1"


async def test_agent_settings_accept_ollama_provider(client: AsyncClient):
    pid = (await client.post("/api/v1/projects", json={"name": "OllamaSettings"})).json()["id"]
    resp = await client.put(
        f"/api/v1/projects/{pid}/agent/settings",
        json={"provider": "ollama", "model": "llama3.1"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["provider"] == "ollama"
    assert body["model"] == "llama3.1"
