"""Full-text search (docs/STEP6-SPEC.md §2): FTS5 sync on every write path, ranking, fallback."""
import os

os.environ["OGI_DB_PATH"] = ":memory:"
os.environ["OGI_USE_SQLITE"] = "true"

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from ogi.db import database as db_module
from ogi.main import app
from ogi.store.search_store import (
    SearchStore,
    ensure_search_index,
    fts_match_expression,
    plain_snippet,
    query_terms,
    split_highlights,
)

API = "/api/v1"


def test_query_parsing_strips_fts_syntax():
    assert query_terms('jean "dup* OR (x)') == ["jean", "dup", "OR", "x"]
    assert fts_match_expression("Hélène dup") == '"Hélène"* AND "dup"*'
    assert fts_match_expression("  ** ") is None


def test_highlight_markers_and_plain_snippet():
    snippet, ranges = split_highlights("a \x02Lyon\x03 b")
    assert snippet == "a Lyon b" and ranges == [(2, 6)]
    snip, ranges = plain_snippet("Born in Lyon in 1958", ["lyon"])
    assert snip[ranges[0][0]:ranges[0][1]] == "Lyon"


@pytest.fixture
async def client():
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        async with app.router.lifespan_context(app):
            yield c


async def _inv(client: AsyncClient, name: str = "Search") -> str:
    resp = await client.post(f"{API}/investigations", json={"name": name})
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _search(client: AsyncClient, iid: str | None, q: str, **params) -> list[dict]:
    url = f"{API}/investigations/{iid}/search" if iid else f"{API}/search"
    resp = await client.get(url, params={"q": q, **params})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["engine"] == "fts5"
    return body["hits"]


async def test_entities_notes_sources_clusters_are_indexed(client: AsyncClient):
    iid = await _inv(client)
    base = f"{API}/investigations/{iid}"
    ent = (await client.post(f"{base}/entities", json={
        "type": "Person", "value": "Hélène Dupont",
        "properties": {"employer": {"name": "Zorglub Industries"}, "phone": "0612345678"},
        "tags": ["suspect"],
    })).json()
    await client.post(f"{base}/notes", json={"body": "Met her at the **quayside** market", "entity_id": ent["id"]})
    await client.post(f"{base}/sources", json={"url": "https://news.example/zeppelin", "title": "Zeppelin story"})
    await client.post(f"{base}/clusters", json={"name": "Famille Dupont", "entity_ids": [ent["id"]]})

    # Accent-insensitive prefix match on the value; entity hit carries type + entity_id.
    hits = await _search(client, iid, "helene dup")
    assert hits[0]["kind"] == "entity" and hits[0]["entity_id"] == ent["id"]
    assert hits[0]["entity_type"] == "Person" and hits[0]["title"] == "Hélène Dupont"
    first = hits[0]
    a, b = first["highlights"][0]
    assert first["snippet"][a:b].lower().startswith("h")

    # Nested property values and tags.
    assert [h["entity_id"] for h in await _search(client, iid, "zorglub")] == [ent["id"]]
    assert [h["entity_id"] for h in await _search(client, iid, "suspect")] == [ent["id"]]
    assert [h["kind"] for h in await _search(client, iid, "0612345678")] == ["entity"]

    # Note hit: titled with the entity value, focus target = entity.
    (note,) = await _search(client, iid, "quayside")
    assert note["kind"] == "note" and note["entity_id"] == ent["id"] and note["title"] == "Hélène Dupont"
    assert "quayside" in note["snippet"]

    (src,) = await _search(client, iid, "zeppelin")
    assert src["kind"] == "source" and src["title"] == "Zeppelin story"

    kinds = {h["kind"] for h in await _search(client, iid, "dupont")}
    assert kinds == {"entity", "cluster"}
    assert {h["kind"] for h in await _search(client, iid, "dupont", kinds="cluster")} == {"cluster"}

    # Same handlers under /projects for the UI.
    resp = await client.get(f"{API}/projects/{iid}/search", params={"q": "zorglub"})
    assert resp.status_code == 200 and len(resp.json()["hits"]) == 1


async def test_index_follows_update_delete_bulk_and_merge(client: AsyncClient):
    iid = await _inv(client)
    base = f"{API}/investigations/{iid}"
    eid = (await client.post(f"{base}/entities", json={"type": "Person", "value": "Albert Quixote"})).json()["id"]
    assert len(await _search(client, iid, "quixote")) == 1

    await client.patch(f"{base}/entities/{eid}", json={"value": "Albert Sancho", "properties": {"alias": "Rocinante"}})
    assert await _search(client, iid, "quixote") == []
    assert len(await _search(client, iid, "rocinante")) == 1

    assert (await client.delete(f"{base}/entities/{eid}")).status_code == 204
    assert await _search(client, iid, "sancho") == []

    bulk = await client.post(f"{base}/entities/bulk", json={
        "entities": [
            {"ref": "a", "type": "Person", "value": "Ignatius Reilly", "properties": {"city": "New Orleans"}},
            {"ref": "b", "type": "Person", "value": "Reilly Ignatius", "properties": {"city": "New Orleans"}},
        ],
        "notes": [{"body": "Valve problems", "entity": "a"}],
    })
    assert bulk.status_code == 200, bulk.text
    assert {h["kind"] for h in await _search(client, iid, "ignatius")} == {"entity"}
    assert len(await _search(client, iid, "valve")) == 1

    match = (await client.get(f"{base}/resolution/matches")).json()["matches"][0]
    keep, dup = match["entity_ids"]
    assert (await client.post(f"{base}/resolution/merge", json={"keep_id": keep, "merge_ids": [dup]})).status_code == 200
    hits = await _search(client, iid, "ignatius")
    assert [h["entity_id"] for h in hits] == [keep]

    # Deleting the investigation removes every document (FK cascade fires the triggers).
    assert (await client.delete(f"{API}/projects/{iid}")).status_code in (200, 204)
    assert await _search(client, None, "ignatius") == []


async def test_global_search_and_project_scoping(client: AsyncClient):
    a = await _inv(client, "Alpha")
    b = await _inv(client, "Beta")
    for iid in (a, b):
        await client.post(f"{API}/investigations/{iid}/entities", json={"type": "Domain", "value": "xylophone-corp.example"})
    assert len(await _search(client, a, "xylophone")) == 1
    hits = await _search(client, None, "xylophone")
    assert {h["project_name"] for h in hits} == {"Alpha", "Beta"}
    assert (await client.get(f"{API}/investigations/{a}/search", params={"q": ""})).status_code == 422


async def test_startup_rebuilds_missing_or_stale_index(client: AsyncClient):
    iid = await _inv(client)
    await client.post(f"{API}/investigations/{iid}/entities", json={"type": "Person", "value": "Quentin Rebuild"})
    async with db_module.engine.begin() as conn:  # type: ignore[union-attr]
        await conn.execute(text("DROP TABLE search_fts"))
        await conn.execute(text("DROP TABLE search_docs"))
        assert await ensure_search_index(conn) == "rebuilt"
        assert await ensure_search_index(conn) == "ready"
    assert len(await _search(client, iid, "rebuild")) == 1


async def test_like_fallback_matches_same_fields(client: AsyncClient, monkeypatch):
    iid = await _inv(client)
    base = f"{API}/investigations/{iid}"
    eid = (await client.post(f"{base}/entities", json={
        "type": "Person", "value": "Wilhelmina Fallback", "properties": {"employer": "Umbrella"},
    })).json()["id"]
    await client.post(f"{base}/notes", json={"body": "umbrella meeting", "entity_id": eid})

    async def no_fts(self):  # PostgreSQL behaves like this
        return False

    monkeypatch.setattr(SearchStore, "_has_fts", no_fts)
    resp = await client.get(f"{base}/search", params={"q": "umbrella"})
    body = resp.json()
    assert body["engine"] == "like"
    assert {(h["kind"], h["entity_id"]) for h in body["hits"]} == {("entity", eid), ("note", eid)}
    entity_hit = next(h for h in body["hits"] if h["kind"] == "entity")
    a, b = entity_hit["highlights"][0]
    assert entity_hit["snippet"][a:b] == "Umbrella"
