"""Transform results are stored with confidence=probable, accessed_at=now, source=<transform>."""
import os

os.environ["OGI_DB_PATH"] = ":memory:"
os.environ["OGI_USE_SQLITE"] = "true"

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient

from ogi.api.dependencies import get_transform_engine
from ogi.db import database as db_module
from ogi.engine.job_runner import get_job_runner
from ogi.main import app
from ogi.models import Edge, Entity, EntityType, TransformResult
from ogi.models.provenance import Confidence
from ogi.store.entity_store import EntityStore
from ogi.transforms.base import BaseTransform, TransformConfig


class _ProvenanceTransform(BaseTransform):
    name = "test_provenance"
    display_name = "Test Provenance"
    description = "offline"
    input_types = [EntityType.DOMAIN]
    output_types = [EntityType.SUBDOMAIN]
    category = "Test"

    async def run(self, entity: Entity, config: TransformConfig) -> TransformResult:
        child = Entity(type=EntityType.SUBDOMAIN, value=f"api.{entity.value}", source="whatever")
        edge = Edge(source_id=entity.id, target_id=child.id, label="has subdomain")
        return TransformResult(entities=[child], edges=[edge])


@pytest.fixture
async def client():
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        async with app.router.lifespan_context(app):
            yield c


async def test_transform_results_get_probable_confidence(client: AsyncClient):
    engine = get_transform_engine()
    engine.register(_ProvenanceTransform())
    try:
        pid = (await client.post("/api/v1/projects", json={"name": "Prov"})).json()["id"]
        eid = (
            await client.post(f"/api/v1/projects/{pid}/entities", json={"type": "Domain", "value": "example.com"})
        ).json()["id"]
        before = datetime.now(timezone.utc) - timedelta(seconds=1)
        run = (
            await client.post(
                "/api/v1/transforms/test_provenance/run",
                json={"entity_id": eid, "project_id": pid, "config": {"settings": {}}},
            )
        ).json()
        await get_job_runner().wait(UUID(run["id"]), timeout=10)

        entities = (await client.get(f"/api/v1/investigations/{pid}/entities", params={"type": "Subdomain"})).json()
        assert len(entities) == 1
        child = entities[0]
        assert child["confidence"] == "probable"
        assert child["source"] == "test_provenance"
        accessed = datetime.fromisoformat(child["accessed_at"].replace("Z", "+00:00"))
        if accessed.tzinfo is None:
            accessed = accessed.replace(tzinfo=timezone.utc)
        assert accessed >= before

        rels = (await client.get(f"/api/v1/investigations/{pid}/relationships")).json()
        assert len(rels) == 1
        assert rels[0]["confidence"] == "probable"
        assert rels[0]["accessed_at"] is not None
        assert rels[0]["source_transform"] == "test_provenance"

        # The input entity (manual, plausible) is untouched.
        root = (await client.get(f"/api/v1/investigations/{pid}/entities/{eid}")).json()
        assert root["confidence"] == "plausible"
    finally:
        engine.unregister("test_provenance")


async def test_entity_store_save_never_downgrades_confidence(client: AsyncClient):
    pid = (await client.post("/api/v1/projects", json={"name": "Prov2"})).json()["id"]
    await client.post(
        f"/api/v1/projects/{pid}/entities",
        json={"type": "Domain", "value": "confirmed.example", "confidence": "confirmed"},
    )
    assert db_module.async_session_maker is not None
    async with db_module.async_session_maker() as session:
        saved = await EntityStore(session).save(
            UUID(pid),
            Entity(type=EntityType.DOMAIN, value="confirmed.example", confidence=Confidence.PROBABLE, source="t"),
        )
        assert saved.confidence == Confidence.CONFIRMED
