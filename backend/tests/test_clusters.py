"""Clusters (docs/STEP4-SPEC.md §1): CRUD, membership rule, cleanup, export/bulk/summary."""
import os

os.environ["OGI_DB_PATH"] = ":memory:"
os.environ["OGI_USE_SQLITE"] = "true"

from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from ogi.main import app

API = "/api/v1"


@pytest.fixture
async def client():
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        async with app.router.lifespan_context(app):
            yield c


async def _inv(client: AsyncClient, name: str = "Inv") -> str:
    resp = await client.post(f"{API}/investigations", json={"name": name})
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _entity(client: AsyncClient, iid: str, value: str, type_: str = "Person") -> str:
    resp = await client.post(f"{API}/investigations/{iid}/entities", json={"type": type_, "value": value})
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _base(kind: str, iid: str) -> str:
    return f"{API}/{kind}/{iid}/clusters"


@pytest.mark.parametrize("kind", ["investigations", "projects"])
async def test_cluster_crud_on_both_mounts(client: AsyncClient, kind: str):
    iid = await _inv(client)
    e1 = await _entity(client, iid, "Jean Dupont")
    base = _base(kind, iid)

    resp = await client.post(base, json={"name": "  Famille   Dupont ", "color": "#ff00aa", "entity_ids": [e1, e1]})
    assert resp.status_code == 201, resp.text
    c = resp.json()
    assert c["name"] == "Famille Dupont" and c["color"] == "#FF00AA"
    assert c["entity_ids"] == [e1] and c["collapsed"] is False and c["notes"] == ""
    assert c["project_id"] == iid

    default = (await client.post(base, json={"name": "Entreprise X"})).json()
    assert default["color"] == "#8E8E93" and default["entity_ids"] == []

    listed = (await client.get(base)).json()
    assert [x["name"] for x in listed] == ["Famille Dupont", "Entreprise X"]  # oldest first

    assert (await client.get(f"{base}/{c['id']}")).json()["id"] == c["id"]
    patched = await client.patch(f"{base}/{c['id']}", json={"collapsed": True, "notes": "n", "color": "#00ff00"})
    assert patched.status_code == 200, patched.text
    assert patched.json()["collapsed"] is True and patched.json()["color"] == "#00FF00"

    assert (await client.delete(f"{base}/{c['id']}")).status_code == 204
    assert (await client.get(f"{base}/{c['id']}")).status_code == 404
    # Entities are kept
    assert (await client.get(f"{API}/investigations/{iid}/entities/{e1}")).status_code == 200


async def test_both_mounts_share_data(client: AsyncClient):
    iid = await _inv(client)
    created = (await client.post(_base("projects", iid), json={"name": "A"})).json()
    got = await client.get(f"{_base('investigations', iid)}/{created['id']}")
    assert got.status_code == 200 and got.json()["name"] == "A"


async def test_validation_errors(client: AsyncClient):
    iid = await _inv(client)
    base = _base("investigations", iid)
    assert (await client.post(base, json={"name": "A", "color": "red"})).status_code == 422
    assert (await client.post(base, json={"name": "   "})).status_code == 422
    assert (await client.post(base, json={"name": "x" * 121})).status_code == 422
    assert (await client.get(f"{API}/investigations/{uuid4()}/clusters")).status_code == 404
    assert (await client.get(f"{API}/projects/{uuid4()}/clusters")).status_code == 404
    assert (await client.get(f"{base}/{uuid4()}")).status_code == 404


async def test_duplicate_name_is_409_case_insensitive(client: AsyncClient):
    iid = await _inv(client)
    base = _base("investigations", iid)
    first = (await client.post(base, json={"name": "Famille Dupont"})).json()
    dup = await client.post(base, json={"name": "famille DUPONT"})
    assert dup.status_code == 409
    assert dup.json()["error"]["details"]["existing_id"] == first["id"]

    other = (await client.post(base, json={"name": "Other"})).json()
    rename = await client.patch(f"{base}/{other['id']}", json={"name": "FAMILLE dupont"})
    assert rename.status_code == 409
    # Renaming to its own name (different case) is fine
    same = await client.patch(f"{base}/{first['id']}", json={"name": "FAMILLE DUPONT"})
    assert same.status_code == 200 and same.json()["name"] == "FAMILLE DUPONT"

    # Same name in another investigation is allowed
    iid2 = await _inv(client, "Other inv")
    assert (await client.post(_base("investigations", iid2), json={"name": "Famille Dupont"})).status_code == 201


async def test_foreign_entity_id_is_400(client: AsyncClient):
    iid = await _inv(client)
    other = await _inv(client, "Other")
    foreign = await _entity(client, other, "Stranger")
    base = _base("investigations", iid)

    resp = await client.post(base, json={"name": "A", "entity_ids": [foreign]})
    assert resp.status_code == 400
    assert resp.json()["error"]["details"]["entity_ids"] == [foreign]
    assert (await client.get(base)).json() == []

    c = (await client.post(base, json={"name": "A"})).json()
    assert (await client.post(f"{base}/{c['id']}/members", json={"entity_ids": [str(uuid4())]})).status_code == 400
    assert (await client.patch(f"{base}/{c['id']}", json={"entity_ids": [foreign]})).status_code == 400


async def test_members_add_remove_and_move_between_clusters(client: AsyncClient):
    iid = await _inv(client)
    e1, e2, e3 = [await _entity(client, iid, v) for v in ("A", "B", "C")]
    base = _base("projects", iid)
    a = (await client.post(base, json={"name": "A", "entity_ids": [e1, e2]})).json()
    b = (await client.post(base, json={"name": "B"})).json()

    # Adding e2 to B removes it from A
    resp = await client.post(f"{base}/{b['id']}/members", json={"entity_ids": [e2, e3]})
    assert resp.status_code == 200 and resp.json()["entity_ids"] == [e2, e3]
    assert (await client.get(f"{base}/{a['id']}")).json()["entity_ids"] == [e1]

    # Adding again is a no-op (no duplicates, order kept)
    again = (await client.post(f"{base}/{b['id']}/members", json={"entity_ids": [e3, e2]})).json()
    assert again["entity_ids"] == [e2, e3]

    # Remove: unknown ids ignored
    removed = await client.request(
        "DELETE", f"{base}/{b['id']}/members", json={"entity_ids": [e2, str(uuid4())]}
    )
    assert removed.status_code == 200 and removed.json()["entity_ids"] == [e3]

    # Creating a cluster with e1 moves it out of A
    c = (await client.post(base, json={"name": "C", "entity_ids": [e1]})).json()
    assert c["entity_ids"] == [e1]
    assert (await client.get(f"{base}/{a['id']}")).json()["entity_ids"] == []

    # PATCH entity_ids replaces the list and moves members too
    patched = (await client.patch(f"{base}/{a['id']}", json={"entity_ids": [e3, e1]})).json()
    assert patched["entity_ids"] == [e3, e1]
    assert (await client.get(f"{base}/{b['id']}")).json()["entity_ids"] == []
    assert (await client.get(f"{base}/{c['id']}")).json()["entity_ids"] == []


async def test_entity_delete_removes_id_from_clusters(client: AsyncClient):
    iid = await _inv(client)
    e1, e2, e3, e4 = [await _entity(client, iid, v) for v in ("A", "B", "C", "D")]
    base = _base("investigations", iid)
    c = (await client.post(base, json={"name": "A", "entity_ids": [e1, e2, e3, e4]})).json()

    # Agent route
    assert (await client.delete(f"{API}/investigations/{iid}/entities/{e1}")).status_code == 204
    assert (await client.get(f"{base}/{c['id']}")).json()["entity_ids"] == [e2, e3, e4]
    # Legacy single delete
    assert (await client.delete(f"{API}/projects/{iid}/entities/{e2}")).status_code == 204
    assert (await client.get(f"{base}/{c['id']}")).json()["entity_ids"] == [e3, e4]
    # Legacy bulk delete
    resp = await client.post(f"{API}/projects/{iid}/entities/bulk-delete", json={"entity_ids": [e3, e4]})
    assert resp.status_code == 200, resp.text
    assert (await client.get(f"{base}/{c['id']}")).json()["entity_ids"] == []


async def test_investigation_delete_cascades_clusters(client: AsyncClient):
    iid = await _inv(client)
    await client.post(_base("investigations", iid), json={"name": "A"})
    assert (await client.delete(f"{API}/investigations/{iid}")).status_code == 204
    assert (await client.get(_base("investigations", iid))).status_code == 404


async def test_export_and_summary_include_clusters(client: AsyncClient):
    iid = await _inv(client)
    e1 = await _entity(client, iid, "A")
    c = (await client.post(_base("investigations", iid), json={"name": "Fam", "entity_ids": [e1]})).json()

    doc = (await client.get(f"{API}/investigations/{iid}/graph/export")).json()
    assert len(doc["clusters"]) == 1
    assert doc["clusters"][0]["id"] == c["id"] and doc["clusters"][0]["entity_ids"] == [e1]

    s = (await client.get(f"{API}/investigations/{iid}/summary")).json()
    assert s["counts"]["clusters"] == 1
    assert "1 clusters" in s["digest"]

    # Export document re-imports clusters (entity ids act as refs)
    new_iid = await _inv(client, "Copy")
    resp = await client.post(f"{API}/investigations/{new_iid}/entities/bulk", json=doc)
    assert resp.status_code == 200, resp.text
    copied = (await client.get(_base("investigations", new_iid))).json()
    assert len(copied) == 1 and copied[0]["name"] == "Fam"
    new_entities = (await client.get(f"{API}/investigations/{new_iid}/entities")).json()
    assert copied[0]["entity_ids"] == [new_entities[0]["id"]]


async def test_bulk_with_clusters_is_idempotent(client: AsyncClient):
    iid = await _inv(client)
    existing = await _entity(client, iid, "Existing")
    pre = (await client.post(_base("investigations", iid), json={"name": "Famille Dupont"})).json()
    payload = {
        "entities": [
            {"ref": "p1", "type": "Person", "value": "Jean Dupont"},
            {"ref": "p2", "type": "Person", "value": "Marie Dupont"},
        ],
        "clusters": [
            {"name": "famille dupont", "color": "#112233", "entities": ["p1", "p2"]},
            {"name": "Entreprise X", "entities": [existing, "p1"]},
        ],
    }
    first = await client.post(f"{API}/investigations/{iid}/entities/bulk", json=payload)
    assert first.status_code == 200, first.text
    refs = first.json()["refs"]

    def state(rows):
        return {r["name"]: (r["color"], r["entity_ids"]) for r in rows}

    after1 = state((await client.get(_base("investigations", iid))).json())
    # Matched by name: existing cluster reused (fill keeps default color replaced once)
    assert set(after1) == {"Famille Dupont", "Entreprise X"}
    assert after1["Famille Dupont"] == ("#112233", [refs["p2"]])  # p1 moved to Entreprise X
    assert after1["Entreprise X"] == ("#8E8E93", [existing, refs["p1"]])
    ids = {r["name"]: r["id"] for r in (await client.get(_base("investigations", iid))).json()}
    assert ids["Famille Dupont"] == pre["id"]

    second = await client.post(f"{API}/investigations/{iid}/entities/bulk", json=payload)
    assert second.status_code == 200, second.text
    after2 = state((await client.get(_base("investigations", iid))).json())
    assert after2 == after1


async def test_bulk_cluster_validation(client: AsyncClient):
    iid = await _inv(client)
    resp = await client.post(
        f"{API}/investigations/{iid}/entities/bulk",
        json={"clusters": [{"name": "A", "entities": ["nope"]}, {"name": "a"}]},
    )
    assert resp.status_code == 422
    details = resp.json()["error"]["details"]
    assert {d["kind"] for d in details} == {"cluster"}
    assert len(details) == 2
    assert (await client.get(_base("investigations", iid))).json() == []
