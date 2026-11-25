"""Bulk upsert (POST /investigations/{iid}/entities/bulk) — API spec §4."""
import os

os.environ["OGI_DB_PATH"] = ":memory:"
os.environ["OGI_USE_SQLITE"] = "true"

from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from ogi.main import app
from ogi.models.investigation import BULK_EXAMPLE, MAX_BULK_ENTITIES


@pytest.fixture
async def client():
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        async with app.router.lifespan_context(app):
            yield c


async def _investigation(client: AsyncClient, name: str = "Bulk") -> str:
    resp = await client.post("/api/v1/investigations", json={"name": name})
    assert resp.status_code == 201
    return resp.json()["id"]


async def _bulk(client: AsyncClient, iid: str, payload: dict):
    return await client.post(f"/api/v1/investigations/{iid}/entities/bulk", json=payload)


async def _entities(client: AsyncClient, iid: str) -> list[dict]:
    return (await client.get(f"/api/v1/investigations/{iid}/entities")).json()


async def test_bulk_spec_example_creates_everything(client: AsyncClient):
    iid = await _investigation(client)
    resp = await _bulk(client, iid, BULK_EXAMPLE)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["investigation_id"] == iid
    assert body["created"] == {"entities": 2, "relationships": 1, "notes": 1, "sources": 1, "events": 1}
    assert body["updated"] == {"entities": 0, "relationships": 0}
    assert set(body["refs"]) == {"p1", "o1"}
    assert len(body["entity_ids"]) == 2 and len(body["relationship_ids"]) == 1

    person = (await client.get(f"/api/v1/investigations/{iid}/entities/{body['refs']['p1']}")).json()
    assert person["confidence"] == "probable"
    assert person["properties"] == {"city": "Lyon"}
    assert person["source_url"] == "https://example.org/article"
    sources = (await client.get(f"/api/v1/investigations/{iid}/sources")).json()
    assert len(sources) == 1  # the entity's source_url and the explicit source are one record
    assert person["source_ids"] == [sources[0]["id"]]
    assert sources[0]["title"] == "Press article"
    assert sources[0]["linked_entity_ids"] == [person["id"]]

    rel = (await client.get(f"/api/v1/investigations/{iid}/relationships")).json()[0]
    assert rel["source_id"] == body["refs"]["p1"] and rel["target_id"] == body["refs"]["o1"]
    assert rel["confidence"] == "plausible"
    notes = (await client.get(f"/api/v1/investigations/{iid}/notes")).json()
    assert notes[0]["entity_id"] == body["refs"]["p1"] and notes[0]["author"] == "agent"
    events = (await client.get(f"/api/v1/investigations/{iid}/events")).json()
    assert events[0]["entity_ids"] == [body["refs"]["p1"]]
    assert events[0]["occurred_at"].startswith("2019-03-01")


async def test_bulk_refs_can_target_existing_uuid(client: AsyncClient):
    iid = await _investigation(client)
    first = (await _bulk(client, iid, {"entities": [{"ref": "d", "type": "Domain", "value": "acme.test"}]})).json()
    domain_id = first["refs"]["d"]
    resp = await _bulk(
        client,
        iid,
        {
            "entities": [{"ref": "ip", "type": "IPAddress", "value": "192.0.2.1"}],
            "relationships": [{"source": domain_id, "target": "ip", "label": "resolves to"}],
            "notes": [{"entity": domain_id, "body": "registrar is cheap"}],
        },
    )
    assert resp.status_code == 200, resp.text
    rel = (await client.get(f"/api/v1/investigations/{iid}/relationships")).json()[0]
    assert rel["source_id"] == domain_id


async def test_bulk_dedupe_by_normalized_value(client: AsyncClient):
    iid = await _investigation(client)
    r1 = (
        await _bulk(
            client,
            iid,
            {
                "entities": [
                    {"ref": "m", "type": "EmailAddress", "value": "John.Doe@Example.com"},
                    {"ref": "t", "type": "PhoneNumber", "value": "+33 6 12 34 56 78"},
                    {"ref": "d", "type": "Domain", "value": "example.com."},
                ]
            },
        )
    ).json()
    r2 = await _bulk(
        client,
        iid,
        {
            "entities": [
                {"ref": "m2", "type": "EmailAddress", "value": "  john.doe@EXAMPLE.com "},
                {"ref": "t2", "type": "PhoneNumber", "value": "+33-6-12-34-56-78"},
                {"ref": "d2", "type": "Domain", "value": "EXAMPLE.COM"},
                # same payload twice -> one entity
                {"ref": "d3", "type": "Domain", "value": "example.com"},
            ]
        },
    )
    body = r2.json()
    assert body["created"]["entities"] == 0
    assert body["refs"]["m2"] == r1["refs"]["m"]
    assert body["refs"]["t2"] == r1["refs"]["t"]
    assert body["refs"]["d2"] == body["refs"]["d3"] == r1["refs"]["d"]
    assert len(await _entities(client, iid)) == 3


async def test_bulk_merge_fill_keeps_higher_confidence_and_unions(client: AsyncClient):
    iid = await _investigation(client)
    await _bulk(
        client,
        iid,
        {
            "entities": [
                {
                    "ref": "p",
                    "type": "Person",
                    "value": "Jean Dupont",
                    "confidence": "confirmed",
                    "tags": ["a"],
                    "properties": {"city": "Lyon"},
                    "notes": "first",
                }
            ]
        },
    )
    resp = await _bulk(
        client,
        iid,
        {
            "entities": [
                {
                    "ref": "p",
                    "type": "Person",
                    "value": "jean  dupont",
                    "confidence": "speculative",
                    "tags": ["b", "a"],
                    "properties": {"city": "Paris", "age": 40},
                    "notes": "second",
                }
            ],
            "merge": "fill",
        },
    )
    body = resp.json()
    assert body["created"]["entities"] == 0 and body["updated"]["entities"] == 1
    entity = (await _entities(client, iid))[0]
    assert entity["confidence"] == "confirmed"
    assert entity["tags"] == ["a", "b"]
    assert entity["properties"] == {"city": "Lyon", "age": 40}
    assert entity["notes"] == "first\n\nsecond"
    assert entity["value"] == "Jean Dupont"

    # fill raises confidence when the new value is higher
    await _bulk(client, iid, {"entities": [{"type": "Person", "value": "Jean Dupont", "confidence": "confirmed"}]})
    await _bulk(client, iid, {"entities": [{"type": "Person", "value": "X", "confidence": "speculative"}]})
    await _bulk(client, iid, {"entities": [{"type": "Person", "value": "x", "confidence": "probable"}]})
    x = (await client.get(f"/api/v1/investigations/{iid}/entities", params={"q": "x"})).json()
    assert [e["confidence"] for e in x] == ["probable"]


async def test_bulk_merge_overwrite_and_skip(client: AsyncClient):
    iid = await _investigation(client)
    base = {"type": "Organization", "value": "ACME", "confidence": "confirmed", "properties": {"a": 1}, "tags": ["x"]}
    await _bulk(client, iid, {"entities": [base]})

    skip = await _bulk(
        client,
        iid,
        {"entities": [{**base, "confidence": "speculative", "properties": {"b": 2}}], "merge": "skip"},
    )
    assert skip.json()["updated"]["entities"] == 0
    entity = (await _entities(client, iid))[0]
    assert entity["confidence"] == "confirmed" and entity["properties"] == {"a": 1}

    over = await _bulk(
        client,
        iid,
        {
            "entities": [{"type": "Organization", "value": "acme", "confidence": "speculative", "properties": {"b": 2}}],
            "merge": "overwrite",
        },
    )
    assert over.json()["updated"]["entities"] == 1
    entity = (await _entities(client, iid))[0]
    assert entity["confidence"] == "speculative"
    assert entity["properties"] == {"b": 2}
    assert entity["tags"] == ["x"]  # not given -> untouched
    assert entity["value"] == "acme"


async def test_bulk_relationship_dedupe(client: AsyncClient):
    iid = await _investigation(client)
    payload = {
        "entities": [
            {"ref": "a", "type": "Person", "value": "A"},
            {"ref": "b", "type": "Person", "value": "B"},
        ],
        "relationships": [
            {"source": "a", "target": "b", "label": "Knows", "confidence": "speculative"},
            {"source": "a", "target": "b", "label": "  knows ", "confidence": "probable"},
        ],
    }
    body = (await _bulk(client, iid, payload)).json()
    assert body["created"]["relationships"] == 1
    again = (await _bulk(client, iid, payload)).json()
    assert again["created"]["relationships"] == 0
    rels = (await client.get(f"/api/v1/investigations/{iid}/relationships")).json()
    assert len(rels) == 1
    assert rels[0]["confidence"] == "probable"


async def test_bulk_is_atomic_on_unknown_ref(client: AsyncClient):
    iid = await _investigation(client)
    resp = await _bulk(
        client,
        iid,
        {
            "entities": [{"ref": "a", "type": "Person", "value": "A", "source_url": "https://ex.org/a"}],
            "relationships": [
                {"source": "a", "target": "a", "label": "self"},
                {"source": "a", "target": "nope", "label": "broken"},
            ],
            "notes": [{"entity": str(uuid4()), "body": "x"}],
            "sources": [{"url": "https://ex.org/b"}],
        },
    )
    assert resp.status_code == 422
    error = resp.json()["error"]
    assert error["code"] == "BULK_VALIDATION_ERROR"
    kinds = {(d["kind"], d["index"]) for d in error["details"]}
    assert ("relationship", 1) in kinds and ("note", 0) in kinds
    assert all({"kind", "index", "message"} <= set(d) for d in error["details"])

    inv = (await client.get(f"/api/v1/investigations/{iid}")).json()
    assert inv["counts"] == {"entities": 0, "relationships": 0, "notes": 0, "sources": 0, "events": 0}


async def test_bulk_atomic_rollback_on_db_error(client: AsyncClient, monkeypatch):
    """A failure in the write phase (after flushes) also leaves nothing behind."""
    from ogi.services import bulk as bulk_module

    iid = await _investigation(client)
    original = bulk_module.BulkService._merge_event

    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    # Force an error while writing events (second call merges into an existing one).
    await _bulk(client, iid, {"events": [{"title": "E", "occurred_at": "2020-01-01"}]})
    monkeypatch.setattr(bulk_module.BulkService, "_merge_event", staticmethod(boom))
    resp = await _bulk(
        client,
        iid,
        {
            "entities": [{"ref": "a", "type": "Person", "value": "Rollback"}],
            "events": [{"title": "E", "occurred_at": "2020-01-01"}],
        },
    )
    monkeypatch.setattr(bulk_module.BulkService, "_merge_event", original)
    assert resp.status_code == 500
    assert await _entities(client, iid) == []


async def test_bulk_limits(client: AsyncClient):
    iid = await _investigation(client)
    too_many = [{"type": "Person", "value": f"p{i}"} for i in range(MAX_BULK_ENTITIES + 1)]
    resp = await _bulk(client, iid, {"entities": too_many})
    assert resp.status_code == 422
    details = resp.json()["error"]["details"]
    assert details[0]["kind"] == "limit"
    assert await _entities(client, iid) == []


async def test_bulk_schema_error_is_422(client: AsyncClient):
    iid = await _investigation(client)
    resp = await _bulk(client, iid, {"entities": [{"type": "NotAType", "value": "x"}]})
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_bulk_source_url_on_relationship_and_source_refs(client: AsyncClient):
    iid = await _investigation(client)
    resp = await _bulk(
        client,
        iid,
        {
            "sources": [{"ref": "s1", "url": "https://registry.example/acme", "title": "Registry"}],
            "entities": [
                {"ref": "a", "type": "Organization", "value": "ACME", "source_ids": ["s1"]},
                {"ref": "b", "type": "Person", "value": "Boss"},
            ],
            "relationships": [
                {
                    "source": "b",
                    "target": "a",
                    "label": "director of",
                    "source_url": "HTTPS://Registry.example/acme/",
                    "accessed_at": "2026-11-20T10:00:00Z",
                }
            ],
        },
    )
    assert resp.status_code == 200, resp.text
    sources = (await client.get(f"/api/v1/investigations/{iid}/sources")).json()
    assert len(sources) == 1
    src = sources[0]
    assert len(src["linked_entity_ids"]) == 1 and len(src["linked_relationship_ids"]) == 1
    rel = (await client.get(f"/api/v1/investigations/{iid}/relationships")).json()[0]
    assert rel["source_ids"] == [src["id"]]
    assert rel["accessed_at"].startswith("2026-11-20T10:00:00")


async def test_bulk_unknown_investigation_404(client: AsyncClient):
    resp = await _bulk(client, str(uuid4()), {"entities": []})
    assert resp.status_code == 404
