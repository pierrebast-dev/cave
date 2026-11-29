"""Entity resolution (docs/STEP6-SPEC.md §1): normalisation, scoring, API, merge."""
import os

os.environ["OGI_DB_PATH"] = ":memory:"
os.environ["OGI_USE_SQLITE"] = "true"

from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from ogi.engine.resolution import (
    STRONG_THRESHOLD,
    combine,
    find_matches,
    name_key,
    normalize_email,
    normalize_phone,
    pair_key,
)
from ogi.main import app
from ogi.models.edge import Edge
from ogi.models.entity import Entity, EntityType

API = "/api/v1"
PID = uuid4()


def ent(type_: EntityType, value: str, **props) -> Entity:
    return Entity(type=type_, value=value, properties=props, project_id=PID)


# ── Normalisation ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("  Paul@Martin-Fils.EXAMPLE ", "paul@martin-fils.example"),
        ("mailto:a.b@x.org", "a.b@x.org"),
        ("not an email", None),
        ("a@b", None),
    ],
)
def test_normalize_email(raw, expected):
    assert normalize_email(raw) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("06 12 34 56 78", "+33612345678"),
        ("+33 (0)6 12 34 56 78", "+33612345678"),
        ("0033 6.12.34.56.78", "+33612345678"),
        ("+33612345678", "+33612345678"),
        ("612345678", "+33612345678"),
        ("+1 (415) 555-0100", "+14155550100"),
        ("12-34", None),
        ("", None),
    ],
)
def test_normalize_phone_e164_default_fr(raw, expected):
    assert normalize_phone(raw) == expected


def test_normalize_phone_other_region():
    assert normalize_phone("079 123 45 67", default_region="CH") == "+41791234567"


def test_name_key_is_order_case_and_accent_insensitive():
    assert name_key("DUPONT  Hélène") == name_key("helene dupont") == "dupont helene"
    assert name_key("Madonna") is None


def test_combine_independent_evidence():
    assert combine([]) == 0
    assert combine([0.5, 0.5]) == 0.75
    assert combine([0.9]) == 0.9
    assert combine([1.0, 0.1]) == 1.0


# ── Scoring ──────────────────────────────────────────────────────────────────


def _pairs(matches):
    return {m.pair_key: m for m in matches}


def test_same_email_property_is_a_strong_link():
    person = ent(EntityType.PERSON, "Paul Martin", email="PAUL@martin-fils.example ")
    email = ent(EntityType.EMAIL_ADDRESS, "paul@martin-fils.example")
    (m,) = find_matches([person, email])
    assert m.reasons[0].code == "same_email" and m.reasons[0].detail == "paul@martin-fils.example"
    assert m.score == 0.9 and m.strong and m.kind == "link"


def test_same_phone_in_different_formats_is_a_duplicate():
    a = ent(EntityType.PERSON, "Jean Dupont", phone="06 12 34 56 78")
    b = ent(EntityType.PERSON, "J. Dupont", mobile="+33 6 12 34 56 78")
    (m,) = find_matches([a, b])
    assert m.reasons[0].code == "same_phone" and m.reasons[0].detail == "+33612345678"
    assert m.kind == "duplicate" and m.strong


def test_name_plus_city_beats_name_alone_and_homonyms_are_skipped():
    a = ent(EntityType.PERSON, "Jean Dupont", city="Lyon")
    b = ent(EntityType.PERSON, "DUPONT Jean", city="Lyon, France")
    c = ent(EntityType.PERSON, "Jean Dupont")  # no city: same name only
    d = ent(EntityType.PERSON, "Jean Dupont", city="Brest")  # other city: homonym
    pairs = _pairs(find_matches([a, b, c, d]))
    ab = pairs[pair_key(a.id, b.id)]
    assert ab.reasons[0].code == "name_city" and ab.score >= STRONG_THRESHOLD
    ac = pairs[pair_key(a.id, c.id)]
    assert [r.code for r in ac.reasons] == ["same_name"] and not ac.strong
    assert pair_key(a.id, d.id) not in pairs


def test_city_from_located_in_edge():
    lyon = ent(EntityType.LOCATION, "Lyon, France")
    a = ent(EntityType.PERSON, "Anne Martin")
    b = ent(EntityType.PERSON, "Martin Anne")
    edges = [
        Edge(source_id=a.id, target_id=lyon.id, label="lives_in", project_id=PID),
        Edge(source_id=b.id, target_id=lyon.id, label="located_in", project_id=PID),
    ]
    m = _pairs(find_matches([lyon, a, b], edges))[pair_key(a.id, b.id)]
    assert m.reasons[0].code == "name_city" and "Lyon" in m.reasons[0].detail


def test_shared_identifier_property_and_noise_cap():
    a = ent(EntityType.ORGANIZATION, "Acme SAS", siret="12345678900011")
    b = ent(EntityType.ORGANIZATION, "ACME", siret="12345678900011")
    many = [ent(EntityType.IP_ADDRESS, f"10.0.0.{i}", record_type="A", asn="AS1234") for i in range(12)]
    matches = find_matches([a, b, *many])
    assert [m.pair_key for m in matches] == [pair_key(a.id, b.id)]  # asn shared by 12 -> skipped
    assert matches[0].reasons[0].code == "shared_property" and "siret" in matches[0].reasons[0].detail


def test_value_used_as_property_and_email_domain():
    user = ent(EntityType.USERNAME, "pmartin69")
    person = ent(EntityType.PERSON, "Paul Martin", handle="PMartin69")
    domain = ent(EntityType.DOMAIN, "martin-fils.example")
    email = ent(EntityType.EMAIL_ADDRESS, "paul@martin-fils.example")
    pairs = _pairs(find_matches([user, person, domain, email]))
    assert pairs[pair_key(user.id, person.id)].reasons[0].code == "value_in_property"
    de = pairs[pair_key(domain.id, email.id)]
    assert de.reasons[0].code == "email_domain" and de.kind == "link" and not de.strong


def test_min_score_dismissed_and_connected():
    a = ent(EntityType.DOMAIN, "example.org")
    b = ent(EntityType.DOMAIN, "Example.org.")
    edge = Edge(source_id=a.id, target_id=b.id, label="same_as", project_id=PID)
    (m,) = find_matches([a, b], [edge])
    assert m.reasons[0].code == "same_value" and m.connected and m.kind == "duplicate"
    assert find_matches([a, b], dismissed=[pair_key(b.id, a.id)]) == []
    assert find_matches([a, b], min_score=0.999) == []


def test_no_false_positive_on_unrelated_entities():
    entities = [
        ent(EntityType.PERSON, "Henri Martin", birth_date="1931-02-11"),
        ent(EntityType.PERSON, "Jeanne Roux", birth_date="1934-06-03"),
        ent(EntityType.ORGANIZATION, "Martin & Fils SARL"),
        ent(EntityType.LOCATION, "Lyon, France"),
    ]
    assert find_matches(entities) == []


# ── API ──────────────────────────────────────────────────────────────────────


@pytest.fixture
async def client():
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        async with app.router.lifespan_context(app):
            yield c


async def _inv(client: AsyncClient) -> str:
    resp = await client.post(f"{API}/investigations", json={"name": "Resolution"})
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _entity(client: AsyncClient, iid: str, type_: str, value: str, **props) -> str:
    resp = await client.post(
        f"{API}/investigations/{iid}/entities", json={"type": type_, "value": value, "properties": props}
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


@pytest.mark.parametrize("kind", ["investigations", "projects"])
async def test_matches_endpoint_and_dismissals(client: AsyncClient, kind: str):
    iid = await _inv(client)
    p = await _entity(client, iid, "Person", "Paul Martin", email="paul@martin-fils.example")
    e = await _entity(client, iid, "EmailAddress", "Paul@Martin-Fils.example")
    await _entity(client, iid, "Person", "Jeanne Roux")
    base = f"{API}/{kind}/{iid}/resolution"

    body = (await client.get(f"{base}/matches")).json()
    assert body["total"] == 1 and body["entity_count"] == 3 and body["strong_threshold"] == STRONG_THRESHOLD
    m = body["matches"][0]
    assert set(m["entity_ids"]) == {p, e} and m["strong"] is True and m["kind"] == "link"
    assert m["reasons"][0] == {"code": "same_email", "label": "Same email", "detail": "paul@martin-fils.example",
                               "weight": 0.9}
    assert {x["value"] for x in m["entities"]} == {"Paul Martin", "Paul@Martin-Fils.example"}

    assert (await client.get(f"{base}/matches", params={"kind": "duplicate"})).json()["total"] == 0

    assert (await client.post(f"{base}/dismissals", json={"entity_ids": [e, p]})).status_code == 204
    assert (await client.post(f"{base}/dismissals", json={"entity_ids": [p, e]})).status_code == 204  # idempotent
    after = (await client.get(f"{base}/matches")).json()
    assert after["total"] == 0 and after["dismissed_count"] == 1
    assert (await client.get(f"{base}/matches", params={"include_dismissed": True})).json()["total"] == 1
    assert (await client.delete(f"{base}/dismissals")).status_code == 204
    assert (await client.get(f"{base}/matches")).json()["total"] == 1

    bad = await client.post(f"{base}/dismissals", json={"entity_ids": [p, str(uuid4())]})
    assert bad.status_code == 400


async def test_merge_moves_everything_and_deletes_duplicate(client: AsyncClient):
    iid = await _inv(client)
    base = f"{API}/investigations/{iid}"
    keep = await _entity(client, iid, "Person", "Jean Dupont", city="Lyon")
    dup = await _entity(client, iid, "Person", "DUPONT Jean", city="Lyon", phone="0612345678")
    org = await _entity(client, iid, "Organization", "Acme")
    other = await _entity(client, iid, "Person", "Marie Curie")

    async def rel(s, t, label):
        r = await client.post(f"{base}/relationships", json={"source_id": s, "target_id": t, "label": label})
        assert r.status_code in (200, 201), r.text
        return r.json()["id"]

    kept_edge = await rel(keep, org, "works_at")
    dup_edge = await rel(dup, org, "Works_At")  # duplicate of kept_edge after merge
    moved = await rel(other, dup, "knows")
    loop = await rel(keep, dup, "same_as")  # becomes a self-loop
    note = (await client.post(f"{base}/notes", json={"body": "seen in Lyon", "entity_id": dup})).json()["id"]
    edge_note = (await client.post(f"{base}/notes", json={"body": "payslip", "relationship_id": dup_edge})).json()["id"]
    cluster = (await client.post(f"{base}/clusters", json={"name": "Dupont", "entity_ids": [dup, other]})).json()
    event = (await client.post(f"{base}/events", json={"title": "Meeting", "occurred_at": "2024-01-01T00:00:00Z",
                                                        "entity_ids": [dup, other]})).json()

    match = (await client.get(f"{base}/resolution/matches")).json()["matches"][0]
    assert set(match["entity_ids"]) == {keep, dup} and match["kind"] == "duplicate"

    resp = await client.post(f"{base}/resolution/merge", json={"keep_id": keep, "merge_ids": [dup]})
    assert resp.status_code == 200, resp.text
    out = resp.json()
    assert out["merged_ids"] == [dup] and out["notes_moved"] == 1
    assert set(out["relationships_removed"]) == {dup_edge, loop} and out["relationships_moved"] == 1
    entity = out["entity"]
    assert entity["id"] == keep and entity["value"] == "Jean Dupont"
    assert entity["properties"]["phone"] == "0612345678" and entity["properties"]["aliases"] == ["DUPONT Jean"]

    assert (await client.get(f"{base}/entities/{dup}")).status_code == 404
    rels = (await client.get(f"{base}/relationships")).json()
    by_id = {r["id"]: r for r in rels}
    assert set(by_id) == {kept_edge, moved}
    moved_rel = by_id[moved]
    assert (moved_rel.get("target_id") or moved_rel.get("target")) == keep
    assert (await client.get(f"{base}/notes/{note}")).json()["entity_id"] == keep
    assert (await client.get(f"{base}/notes/{edge_note}")).json()["relationship_id"] == kept_edge
    c = (await client.get(f"{base}/clusters/{cluster['id']}")).json()
    assert c["entity_ids"] == [keep, other]
    ev = (await client.get(f"{base}/events/{event['id']}")).json()
    assert ev["entity_ids"] == [keep, other]
    assert (await client.get(f"{base}/resolution/matches")).json()["total"] == 0

    graph = (await client.get(f"{API}/projects/{iid}/graph")).json()
    assert dup not in {e["id"] for e in graph["entities"]}


async def test_merge_validation(client: AsyncClient):
    iid = await _inv(client)
    other_iid = await _inv(client)
    a = await _entity(client, iid, "Person", "Ann Lee")
    foreign = await _entity(client, other_iid, "Person", "Ann Lee")
    url = f"{API}/investigations/{iid}/resolution/merge"
    assert (await client.post(url, json={"keep_id": a, "merge_ids": [a]})).status_code == 400
    assert (await client.post(url, json={"keep_id": a, "merge_ids": [foreign]})).status_code == 400
    assert (await client.post(url, json={"keep_id": a, "merge_ids": []})).status_code == 422
    assert (await client.get(f"{API}/investigations/{other_iid}/entities/{foreign}")).status_code == 200
