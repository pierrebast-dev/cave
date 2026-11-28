"""Agent-facing API (/investigations/...) — docs/API-SPEC-v1.md."""
import os

os.environ["OGI_DB_PATH"] = ":memory:"
os.environ["OGI_USE_SQLITE"] = "true"

from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from ogi.config import settings
from ogi.main import app
from ogi.models.investigation import BULK_EXAMPLE

API = "/api/v1"


@pytest.fixture
async def client():
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        async with app.router.lifespan_context(app):
            yield c


async def _inv(client: AsyncClient, name: str = "Inv") -> str:
    resp = await client.post(f"{API}/investigations", json={"name": name, "description": "d"})
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _entity(client: AsyncClient, iid: str, type_: str, value: str, **extra) -> dict:
    resp = await client.post(f"{API}/investigations/{iid}/entities", json={"type": type_, "value": value, **extra})
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _rel(client: AsyncClient, iid: str, a: str, b: str, label: str = "linked", **extra) -> dict:
    resp = await client.post(
        f"{API}/investigations/{iid}/relationships",
        json={"source_id": a, "target_id": b, "label": label, **extra},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


# ---------------------------------------------------------------------------
# Investigations
# ---------------------------------------------------------------------------


async def test_investigation_crud_and_counts(client: AsyncClient):
    iid = await _inv(client, "Case A")
    inv = (await client.get(f"{API}/investigations/{iid}")).json()
    assert inv["name"] == "Case A" and inv["description"] == "d"
    assert inv["counts"] == {"entities": 0, "relationships": 0, "notes": 0, "sources": 0, "events": 0}

    await client.post(f"{API}/investigations/{iid}/entities/bulk", json=BULK_EXAMPLE)
    inv = (await client.get(f"{API}/investigations/{iid}")).json()
    assert inv["counts"] == {"entities": 2, "relationships": 1, "notes": 1, "sources": 1, "events": 1}
    listed = {i["id"]: i for i in (await client.get(f"{API}/investigations")).json()}
    assert listed[iid]["counts"]["entities"] == 2

    patched = await client.patch(f"{API}/investigations/{iid}", json={"name": "Case B"})
    assert patched.status_code == 200 and patched.json()["name"] == "Case B"
    assert patched.json()["description"] == "d"

    # Same row as the legacy project
    assert (await client.get(f"{API}/projects/{iid}")).json()["name"] == "Case B"

    assert (await client.delete(f"{API}/investigations/{iid}")).status_code == 204
    assert (await client.get(f"{API}/investigations/{iid}")).status_code == 404
    assert (await client.get(f"{API}/investigations/{iid}/entities")).status_code == 404


async def test_unknown_investigation_is_404_everywhere(client: AsyncClient):
    missing = uuid4()
    for path in ("", "/summary", "/graph/export", "/entities", "/relationships", "/notes", "/sources", "/events"):
        resp = await client.get(f"{API}/investigations/{missing}{path}")
        assert resp.status_code == 404, path
        assert resp.json()["error"]["code"] == "HTTP_404"


# ---------------------------------------------------------------------------
# Entities
# ---------------------------------------------------------------------------


async def test_entities_filters_and_pagination(client: AsyncClient):
    iid = await _inv(client)
    for i in range(5):
        await _entity(client, iid, "Domain", f"site{i}.example", confidence="confirmed" if i < 2 else "plausible")
    await _entity(client, iid, "Person", "Alice Site")

    base = f"{API}/investigations/{iid}/entities"
    resp = await client.get(base)
    assert len(resp.json()) == 6 and resp.headers["x-total-count"] == "6"
    assert len((await client.get(base, params={"type": "Domain"})).json()) == 5
    assert len((await client.get(base, params={"confidence": "confirmed"})).json()) == 2
    assert {e["value"] for e in (await client.get(base, params={"q": "SITE"})).json()} >= {"Alice Site"}
    assert len((await client.get(base, params={"q": "site3"})).json()) == 1

    page1 = (await client.get(base, params={"limit": 2, "offset": 0})).json()
    page2 = (await client.get(base, params={"limit": 2, "offset": 2})).json()
    page4 = (await client.get(base, params={"limit": 2, "offset": 6})).json()
    assert len(page1) == 2 and len(page2) == 2 and page4 == []
    assert {e["id"] for e in page1}.isdisjoint({e["id"] for e in page2})
    assert (await client.get(base, params={"limit": 5001})).status_code == 422


async def test_entity_crud_with_provenance(client: AsyncClient):
    iid = await _inv(client)
    ent = await _entity(
        client,
        iid,
        "Person",
        "Jean Dupont",
        confidence="speculative",
        source_url="https://news.example/a",
        accessed_at="2026-11-01T08:00:00Z",
    )
    assert ent["confidence"] == "speculative"
    assert len(ent["source_ids"]) == 1
    # same normalized value -> merged, not duplicated
    again = await _entity(client, iid, "Person", "  jean   DUPONT ", confidence="probable")
    assert again["id"] == ent["id"] and again["confidence"] == "probable"

    url = f"{API}/investigations/{iid}/entities/{ent['id']}"
    patched = (await client.patch(url, json={"confidence": "confirmed", "notes": "checked", "source_url": "https://other.example/b"})).json()
    assert patched["confidence"] == "confirmed" and patched["notes"] == "checked"
    assert len(patched["source_ids"]) == 2
    assert (await client.patch(url, json={"source_ids": [str(uuid4())]})).status_code == 400

    other = await _inv(client, "Other")
    assert (await client.get(f"{API}/investigations/{other}/entities/{ent['id']}")).status_code == 404
    assert (await client.delete(url)).status_code == 204
    assert (await client.get(url)).status_code == 404


async def test_entity_delete_cascades_relationships_and_notes(client: AsyncClient):
    iid = await _inv(client)
    a = await _entity(client, iid, "Person", "A")
    b = await _entity(client, iid, "Person", "B")
    c = await _entity(client, iid, "Person", "C")
    r_ab = await _rel(client, iid, a["id"], b["id"])
    r_bc = await _rel(client, iid, b["id"], c["id"])
    await client.post(f"{API}/investigations/{iid}/notes", json={"body": "on A", "entity_id": a["id"]})
    await client.post(f"{API}/investigations/{iid}/notes", json={"body": "on AB", "relationship_id": r_ab["id"]})
    await client.post(f"{API}/investigations/{iid}/notes", json={"body": "global"})
    ev = (await client.post(
        f"{API}/investigations/{iid}/events",
        json={"title": "meet", "occurred_at": "2020-01-01", "entity_ids": [a["id"], b["id"]]},
    )).json()

    # Warm the graph cache, then delete
    await client.get(f"{API}/projects/{iid}/graph")
    assert (await client.delete(f"{API}/investigations/{iid}/entities/{a['id']}")).status_code == 204

    rels = (await client.get(f"{API}/investigations/{iid}/relationships")).json()
    assert [r["id"] for r in rels] == [r_bc["id"]]
    notes = (await client.get(f"{API}/investigations/{iid}/notes")).json()
    assert [n["body"] for n in notes] == ["global"]
    ev2 = (await client.get(f"{API}/investigations/{iid}/events/{ev['id']}")).json()
    assert ev2["entity_ids"] == [b["id"]]
    graph = (await client.get(f"{API}/projects/{iid}/graph")).json()
    assert a["id"] not in {e["id"] for e in graph["entities"]}
    assert r_ab["id"] not in {e["id"] for e in graph["edges"]}


# ---------------------------------------------------------------------------
# Relationships
# ---------------------------------------------------------------------------


async def test_relationships_crud_filters_and_cross_investigation(client: AsyncClient):
    iid = await _inv(client)
    other = await _inv(client, "Other")
    a = await _entity(client, iid, "Person", "A")
    b = await _entity(client, iid, "Organization", "B")
    x = await _entity(client, other, "Person", "X")

    resp = await client.post(
        f"{API}/investigations/{iid}/relationships",
        json={"source_id": a["id"], "target_id": x["id"], "label": "knows"},
    )
    assert resp.status_code == 400
    assert "another investigation" in resp.json()["error"]["message"]
    resp = await client.post(
        f"{API}/investigations/{iid}/relationships",
        json={"source_id": a["id"], "target_id": str(uuid4()), "label": "knows"},
    )
    assert resp.status_code == 400

    rel = await _rel(client, iid, a["id"], b["id"], "works_at", confidence="probable", notes="from CV")
    assert rel["notes"] == "from CV" and rel["confidence"] == "probable"
    assert (await _rel(client, iid, a["id"], b["id"], "Works_At"))["id"] == rel["id"]
    await _rel(client, iid, b["id"], a["id"], "employs")

    base = f"{API}/investigations/{iid}/relationships"
    assert len((await client.get(base, params={"entity_id": a["id"]})).json()) == 2
    assert len((await client.get(base, params={"label": "WORKS_AT"})).json()) == 1
    assert len((await client.get(base, params={"confidence": "probable"})).json()) == 1
    assert len((await client.get(base, params={"limit": 1, "offset": 1})).json()) == 1

    patched = (await client.patch(f"{base}/{rel['id']}", json={"confidence": "confirmed", "label": "employed by"})).json()
    assert patched["confidence"] == "confirmed" and patched["label"] == "employed by"
    assert (await client.get(f"{API}/investigations/{other}/relationships/{rel['id']}")).status_code == 404
    assert (await client.delete(f"{base}/{rel['id']}")).status_code == 204
    assert (await client.get(f"{base}/{rel['id']}")).status_code == 404


# ---------------------------------------------------------------------------
# Notes / Sources / Events
# ---------------------------------------------------------------------------


async def test_notes_crud(client: AsyncClient):
    iid = await _inv(client)
    a = await _entity(client, iid, "Person", "A")
    base = f"{API}/investigations/{iid}/notes"
    n1 = (await client.post(base, json={"body": "# Title\nmarkdown", "entity_id": a["id"]})).json()
    n2 = (await client.post(base, json={"body": "general", "author": "human"})).json()
    assert n1["author"] == "agent" and n2["author"] == "human" and n2["entity_id"] is None
    assert [n["id"] for n in (await client.get(base, params={"entity_id": a["id"]})).json()] == [n1["id"]]
    assert len((await client.get(base)).json()) == 2
    upd = (await client.patch(f"{base}/{n1['id']}", json={"body": "edited"})).json()
    assert upd["body"] == "edited"
    assert (await client.post(base, json={"body": "x", "entity_id": str(uuid4())})).status_code == 400
    assert (await client.post(base, json={"body": ""})).status_code == 422
    assert (await client.delete(f"{base}/{n1['id']}")).status_code == 204
    assert (await client.get(f"{base}/{n1['id']}")).status_code == 404


async def test_sources_crud_conflict_and_delete_unlinks(client: AsyncClient):
    iid = await _inv(client)
    base = f"{API}/investigations/{iid}/sources"
    src = (await client.post(base, json={"url": "https://Example.org/page/", "title": "Page", "publisher": "Ex"})).json()
    assert src["accessed_at"] is not None
    dup = await client.post(base, json={"url": "https://example.org/page#section"})
    assert dup.status_code == 409
    assert dup.json()["error"]["details"]["existing_id"] == src["id"]

    ent = await _entity(client, iid, "Person", "A", source_ids=[src["id"]])
    ent2 = await _entity(client, iid, "Person", "B", source_url="https://example.org/page")
    rel = await _rel(client, iid, ent["id"], ent2["id"], source_ids=[src["id"]])
    assert ent2["source_ids"] == [src["id"]]
    got = (await client.get(f"{base}/{src['id']}")).json()
    assert set(got["linked_entity_ids"]) == {ent["id"], ent2["id"]}
    assert got["linked_relationship_ids"] == [rel["id"]]

    patched = (await client.patch(f"{base}/{src['id']}", json={"title": "New"})).json()
    assert patched["title"] == "New"

    assert (await client.delete(f"{base}/{src['id']}")).status_code == 204
    for e in (await client.get(f"{API}/investigations/{iid}/entities")).json():
        assert e["source_ids"] == []
    assert (await client.get(f"{API}/investigations/{iid}/relationships")).json()[0]["source_ids"] == []
    graph = (await client.get(f"{API}/projects/{iid}/graph")).json()
    assert all(e["source_ids"] == [] for e in graph["entities"])


async def test_events_crud_and_filters(client: AsyncClient):
    iid = await _inv(client)
    a = await _entity(client, iid, "Person", "A")
    base = f"{API}/investigations/{iid}/events"
    e1 = (await client.post(base, json={"title": "Born", "occurred_at": "1980-05-01", "entity_ids": [a["id"]],
                                        "lat": 45.76, "lon": 4.84, "location_label": "Lyon", "confidence": "confirmed"})).json()
    e2 = (await client.post(base, json={"title": "Moved", "occurred_at": "2010-01-01T12:00:00Z"})).json()
    assert e1["confidence"] == "confirmed" and e2["confidence"] == "plausible"
    assert [e["title"] for e in (await client.get(base)).json()] == ["Born", "Moved"]
    assert [e["title"] for e in (await client.get(base, params={"since": "2000-01-01T00:00:00Z"})).json()] == ["Moved"]
    assert [e["title"] for e in (await client.get(base, params={"until": "2000-01-01T00:00:00Z"})).json()] == ["Born"]
    assert [e["title"] for e in (await client.get(base, params={"entity_id": a["id"]})).json()] == ["Born"]
    assert (await client.post(base, json={"title": "bad", "occurred_at": "2010-01-01", "entity_ids": [str(uuid4())]})).status_code == 400
    assert (await client.post(base, json={"title": "bad", "occurred_at": "2010-01-02", "ends_at": "2010-01-01"})).status_code == 400
    upd = (await client.patch(f"{base}/{e2['id']}", json={"title": "Relocated", "entity_ids": [a["id"]]})).json()
    assert upd["title"] == "Relocated" and upd["entity_ids"] == [a["id"]]
    assert (await client.delete(f"{base}/{e2['id']}")).status_code == 204
    assert (await client.get(f"{base}/{e2['id']}")).status_code == 404


async def test_investigation_events_in_derived_feed_and_timeline(client: AsyncClient):
    iid = await _inv(client)
    a = await _entity(client, iid, "Person", "A")
    await client.post(
        f"{API}/investigations/{iid}/events",
        json={"title": "Meeting", "occurred_at": "2021-06-01T10:00:00Z", "entity_ids": [a["id"]],
              "lat": 48.85, "lon": 2.35, "location_label": "Paris"},
    )
    feed = (await client.get(f"{API}/projects/{iid}/events")).json()["items"]
    inv_events = [e for e in feed if e["event_type"] == "investigation_event"]
    assert len(inv_events) == 1
    ev = inv_events[0]
    assert ev["title"] == "Meeting" and ev["entity_id"] == a["id"]
    assert ev["lat"] == 48.85 and ev["location_label"] == "Paris"
    assert ev["occurred_at"].startswith("2021-06-01T10:00:00")
    timeline = (await client.get(f"{API}/projects/{iid}/timeline")).json()
    assert any("investigation_event" in b["event_types"] for b in timeline["buckets"])


# ---------------------------------------------------------------------------
# Export / summary
# ---------------------------------------------------------------------------


async def test_export_roundtrip_into_new_investigation(client: AsyncClient):
    iid = await _inv(client, "Source case")
    await client.post(f"{API}/investigations/{iid}/entities/bulk", json=BULK_EXAMPLE)
    await client.post(
        f"{API}/investigations/{iid}/entities/bulk",
        json={
            "entities": [{"ref": "d", "type": "Domain", "value": "acme.example", "confidence": "speculative"}],
            "relationships": [{"source": "d", "target": (await client.get(f"{API}/investigations/{iid}/entities", params={"type": "Organization"})).json()[0]["id"], "label": "owned by"}],
            "notes": [{"body": "investigation level"}],
        },
    )
    doc = (await client.get(f"{API}/investigations/{iid}/graph/export")).json()
    assert doc["format"] == "ogi-agent/v1"
    assert doc["investigation"]["name"] == "Source case"
    assert {"entities", "relationships", "notes", "sources", "events", "exported_at"} <= set(doc)
    assert doc["sources"][0]["linked_entity_ids"]

    before = (await client.get(f"{API}/investigations/{iid}")).json()["counts"]
    new_iid = await _inv(client, "Copy")
    resp = await client.post(f"{API}/investigations/{new_iid}/entities/bulk", json=doc)
    assert resp.status_code == 200, resp.text
    after = (await client.get(f"{API}/investigations/{new_iid}")).json()["counts"]
    assert after == before

    # ids are fresh, provenance preserved
    copied = (await client.get(f"{API}/investigations/{new_iid}/entities", params={"type": "Person"})).json()[0]
    assert copied["id"] not in {e["id"] for e in doc["entities"]}
    assert copied["confidence"] == "probable"
    new_source = (await client.get(f"{API}/investigations/{new_iid}/sources")).json()[0]
    assert copied["source_ids"] == [new_source["id"]]

    # Re-importing is idempotent
    again = (await client.post(f"{API}/investigations/{new_iid}/entities/bulk", json=doc)).json()
    assert again["created"] == {"entities": 0, "relationships": 0, "notes": 0, "sources": 0, "events": 0}

    # Legacy JSON import accepts the canonical document too
    legacy_iid = await _inv(client, "Legacy import")
    import json as _json

    files = {"file": ("doc.json", _json.dumps(doc).encode(), "application/json")}
    imp = await client.post(f"{API}/projects/{legacy_iid}/import/json", files=files)
    assert imp.status_code == 200, imp.text
    assert imp.json()["entities_added"] == before["entities"]
    assert (await client.get(f"{API}/investigations/{legacy_iid}")).json()["counts"] == before

    # ...and still accepts the legacy format
    legacy_doc = {"entities": [{"id": "x1", "type": "Domain", "value": "legacy.example"}], "edges": []}
    files = {"file": ("old.json", _json.dumps(legacy_doc).encode(), "application/json")}
    imp = await client.post(f"{API}/projects/{legacy_iid}/import/json", files=files)
    assert imp.status_code == 200 and imp.json()["entities_added"] == 1


async def test_summary_hubs_components_to_verify_and_digest(client: AsyncClient):
    iid = await _inv(client, "Summary case")
    payload = {
        "entities": [
            {"ref": "hub", "type": "Organization", "value": "Hub Corp", "confidence": "confirmed", "source_url": "https://ex.org/hub"},
            *[{"ref": f"p{i}", "type": "Person", "value": f"Person {i}", "confidence": "speculative" if i % 2 else "plausible"} for i in range(4)],
            {"ref": "x", "type": "Domain", "value": "x.example", "confidence": "probable"},
            {"ref": "y", "type": "Domain", "value": "y.example", "confidence": "probable"},
            {"ref": "lonely", "type": "Hash", "value": "deadbeef", "confidence": "confirmed"},
        ],
        "relationships": [
            *[{"source": f"p{i}", "target": "hub", "label": "works_at"} for i in range(4)],
            {"source": "x", "target": "y", "label": "redirects to", "confidence": "confirmed"},
        ],
        "events": [
            {"title": "Founded", "occurred_at": "2001-02-03"},
            {"title": "Raid", "occurred_at": "2024-05-06T07:08:09Z"},
        ],
        "notes": [{"body": "Hub Corp looks like a shell company"}],
    }
    assert (await client.post(f"{API}/investigations/{iid}/entities/bulk", json=payload)).status_code == 200

    s = (await client.get(f"{API}/investigations/{iid}/summary")).json()
    assert s["investigation"]["name"] == "Summary case"
    assert s["counts"] == {"entities": 8, "relationships": 5, "notes": 1, "sources": 1, "events": 2, "clusters": 0}
    assert s["entities_by_type"] == {"Person": 4, "Domain": 2, "Organization": 1, "Hash": 1}
    assert s["confidence"]["entities"] == {"confirmed": 2, "probable": 2, "plausible": 2, "speculative": 2}
    assert s["confidence"]["relationships"] == {"confirmed": 1, "probable": 0, "plausible": 4, "speculative": 0}
    assert s["hubs"][0]["value"] == "Hub Corp" and s["hubs"][0]["degree"] == 4
    assert len(s["hubs"]) <= 10
    assert s["components"]["count"] == 3
    assert s["components"]["largest_size"] == 5
    lonely_id = (await client.get(f"{API}/investigations/{iid}/entities", params={"type": "Hash"})).json()[0]["id"]
    assert s["components"]["isolated_entity_ids"] == [lonely_id]
    assert [t["confidence"] for t in s["to_verify"]] == ["speculative", "speculative", "plausible", "plausible"]
    assert s["unsourced_entities"] == 7
    assert s["timeline"]["count"] == 2
    assert s["timeline"]["first"].startswith("2001-02-03") and s["timeline"]["last"].startswith("2024-05-06")
    assert len(s["recent_entities"]) == 8
    assert 0 < len(s["digest"]) <= 4000
    assert "Hub Corp" in s["digest"]

    md = await client.get(f"{API}/investigations/{iid}/summary", params={"format": "markdown"})
    assert md.status_code == 200
    assert md.headers["content-type"].startswith("text/markdown")
    assert md.text == s["digest"]
    assert md.text.startswith("# Summary case")
    assert "## Hubs" in md.text and "## To verify" in md.text and "## Key events" in md.text


async def test_summary_digest_is_capped(client: AsyncClient):
    iid = (await client.post(f"{API}/investigations", json={"name": "Big " + "x" * 150, "description": "w" * 2000})).json()["id"]
    payload = {
        "entities": [
            {"ref": f"e{i}", "type": "Person", "value": f"Someone with a fairly long name number {i} " + "y" * 60, "confidence": "speculative"}
            for i in range(60)
        ],
        "relationships": [{"source": f"e{i}", "target": f"e{i + 1}", "label": "knows"} for i in range(59)],
        "notes": [{"body": "n" * 500 + str(i)} for i in range(10)],
        "events": [{"title": f"Event {i} " + "z" * 70, "occurred_at": f"20{10 + i % 10}-01-01"} for i in range(20)],
    }
    assert (await client.post(f"{API}/investigations/{iid}/entities/bulk", json=payload)).status_code == 200
    s = (await client.get(f"{API}/investigations/{iid}/summary")).json()
    assert len(s["digest"]) <= 4000
    assert len(s["to_verify"]) == 20 and len(s["hubs"]) == 10 and len(s["recent_entities"]) == 10


async def test_empty_investigation_summary(client: AsyncClient):
    iid = await _inv(client, "Empty")
    s = (await client.get(f"{API}/investigations/{iid}/summary")).json()
    assert s["counts"]["entities"] == 0 and s["hubs"] == [] and s["components"]["count"] == 0
    assert s["timeline"] == {"count": 0, "first": None, "last": None}
    assert s["digest"].startswith("# Empty")


# ---------------------------------------------------------------------------
# Legacy routes, OpenAPI, auth
# ---------------------------------------------------------------------------


async def test_legacy_routes_accept_and_return_provenance(client: AsyncClient):
    pid = (await client.post(f"{API}/projects", json={"name": "Legacy"})).json()["id"]
    plain = (await client.post(f"{API}/projects/{pid}/entities", json={"type": "Domain", "value": "a.example"})).json()
    assert plain["confidence"] == "plausible" and plain["source_url"] == "" and plain["source_ids"] == []
    rich = (await client.post(
        f"{API}/projects/{pid}/entities",
        json={"type": "Domain", "value": "b.example", "confidence": "confirmed", "source_url": "https://whois.example/b"},
    )).json()
    assert rich["confidence"] == "confirmed" and len(rich["source_ids"]) == 1
    edge = (await client.post(
        f"{API}/projects/{pid}/edges",
        json={"source_id": plain["id"], "target_id": rich["id"], "label": "x", "confidence": "speculative", "notes": "n"},
    )).json()
    assert edge["confidence"] == "speculative" and edge["notes"] == "n"
    upd = (await client.patch(f"{API}/projects/{pid}/edges/{edge['id']}", json={"confidence": "probable"})).json()
    assert upd["confidence"] == "probable"
    upd = (await client.patch(f"{API}/projects/{pid}/entities/{plain['id']}", json={"confidence": "confirmed"})).json()
    assert upd["confidence"] == "confirmed"


async def test_openapi_lists_agent_paths(client: AsyncClient):
    spec = (await client.get("/openapi.json")).json()
    paths = spec["paths"]
    for path in (
        "/api/v1/investigations",
        "/api/v1/investigations/{investigation_id}",
        "/api/v1/investigations/{investigation_id}/summary",
        "/api/v1/investigations/{investigation_id}/graph/export",
        "/api/v1/investigations/{investigation_id}/entities",
        "/api/v1/investigations/{investigation_id}/entities/bulk",
        "/api/v1/investigations/{investigation_id}/entities/{entity_id}",
        "/api/v1/investigations/{investigation_id}/relationships",
        "/api/v1/investigations/{investigation_id}/relationships/{relationship_id}",
        "/api/v1/investigations/{investigation_id}/notes",
        "/api/v1/investigations/{investigation_id}/notes/{note_id}",
        "/api/v1/investigations/{investigation_id}/sources",
        "/api/v1/investigations/{investigation_id}/sources/{source_id}",
        "/api/v1/investigations/{investigation_id}/events",
        "/api/v1/investigations/{investigation_id}/events/{event_id}",
    ):
        assert path in paths, path
    bulk = paths["/api/v1/investigations/{investigation_id}/entities/bulk"]["post"]
    assert "agent" in bulk["tags"] and bulk["summary"]
    assert "BULK_VALIDATION_ERROR" in str(bulk["responses"]["422"])
    assert "Jean Dupont" in str(bulk["requestBody"])
    schemas = spec["components"]["schemas"]
    assert "examples" in schemas["InvestigationSummary"]
    assert "Confidence" in schemas


async def test_api_token_enforced_on_agent_routes(client: AsyncClient, monkeypatch):
    iid = await _inv(client)
    monkeypatch.setattr(settings, "api_token", "s3cret-token")
    for method, path in (
        ("get", f"{API}/investigations"),
        ("get", f"{API}/investigations/{iid}/summary"),
        ("post", f"{API}/investigations/{iid}/entities/bulk"),
        ("get", f"{API}/investigations/{iid}/sources"),
    ):
        resp = await getattr(client, method)(path, **({"json": {}} if method == "post" else {}))
        assert resp.status_code == 401, path
    ok = await client.get(f"{API}/investigations/{iid}", headers={"Authorization": "Bearer s3cret-token"})
    assert ok.status_code == 200
    ok = await client.get(f"{API}/investigations/{iid}", headers={"X-API-Token": "s3cret-token"})
    assert ok.status_code == 200


async def test_ids_are_uuid_strings(client: AsyncClient):
    iid = await _inv(client)
    UUID(iid)


async def test_agent_run_api_exposes_phase_plan_and_discoveries(client: AsyncClient):
    """docs/STEP5-SPEC.md §3: run shape returned by start/get/list/cancel."""
    iid = await _inv(client, "AgentRunShape")
    start = await client.post(
        f"{API}/projects/{iid}/agent/start",
        json={
            "prompt": "Map the family",
            "scope": {"mode": "all", "entity_ids": []},
            "provider": "ollama",
            "model": "llama3.1",
            "auto_approve": True,
        },
    )
    assert start.status_code == 201, start.text
    run = start.json()
    assert run["status"] == "pending" and run["phase"] == "plan"
    assert run["plan"] == [] and run["discoveries"] == []
    assert run["config"]["auto_approve"] is True

    listed = (await client.get(f"{API}/projects/{iid}/agent/runs")).json()
    assert listed[0]["id"] == run["id"] and "plan" in listed[0] and "discoveries" in listed[0]
    steps = (await client.get(f"{API}/projects/{iid}/agent/runs/{run['id']}/steps")).json()
    assert [(s["type"], s["status"]) for s in steps] == [("plan", "pending")]

    cancelled = (await client.post(f"{API}/projects/{iid}/agent/runs/{run['id']}/cancel")).json()
    assert cancelled["status"] == "cancelled" and cancelled["phase"] == "done"
    steps = (await client.get(f"{API}/projects/{iid}/agent/runs/{run['id']}/steps")).json()
    assert steps[0]["status"] == "rejected"  # closed: the worker will not pick it up

    spec = (await client.get("/openapi.json")).json()
    schemas = spec["components"]["schemas"]
    assert {"AgentRunRead", "AgentPlanItem", "AgentDiscovery"} <= set(schemas)
    get_run = spec["paths"]["/api/v1/projects/{project_id}/agent/runs/{run_id}"]["get"]
    assert "AgentRunRead" in str(get_run["responses"]["200"])


async def test_agent_approval_rejects_step_not_waiting(client: AsyncClient):
    iid = await _inv(client, "AgentApprovalGuard")
    run = (
        await client.post(
            f"{API}/projects/{iid}/agent/start",
            json={"prompt": "x", "scope": {"mode": "all", "entity_ids": []}, "provider": "ollama", "model": "m"},
        )
    ).json()
    step = (await client.get(f"{API}/projects/{iid}/agent/runs/{run['id']}/steps")).json()[0]
    resp = await client.post(f"{API}/projects/{iid}/agent/runs/{run['id']}/steps/{step['id']}/approve", json={})
    assert resp.status_code == 400
    resp = await client.post(f"{API}/projects/{iid}/agent/runs/{run['id']}/steps/{uuid4()}/reject", json={})
    assert resp.status_code == 404
