"""Entity resolution / coincidence detection (docs/STEP6-SPEC.md §1).

Pure functions: no database access. :func:`find_matches` takes the entities and
edges of one investigation and returns scored entity pairs that are likely
duplicates (same person/thing entered twice) or strongly linked (two different
entities sharing an identifier, e.g. a Person whose ``email`` property is the
value of an EmailAddress entity).

Algorithm (blocking + evidence combination):

1. For every entity, extract normalized *keys*: emails, E.164 phones, a
   token-sorted name key, cities, generic property values, and the entity value.
2. Entities sharing a key are candidate pairs (no O(n²) scan). Keys shared by too
   many entities (``MAX_BLOCK``) are noise (``record_type: A``) and skipped.
3. Each shared key is one *reason* with a weight in 0..1. Reasons of a pair are
   combined as independent evidence: ``score = 1 - Π(1 - w)``.
4. ``strong`` = score ≥ ``STRONG_THRESHOLD``; ``kind`` = ``duplicate`` when both
   entities have the same type and the evidence identifies the same thing,
   otherwise ``link``.
"""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from ogi.models.edge import Edge
from ogi.models.entity import Entity, EntityType

STRONG_THRESHOLD = 0.8
DEFAULT_MIN_SCORE = 0.3
# A key shared by more entities than this is not discriminating (skipped).
MAX_BLOCK = 8

# Reason weights (evidence strength of one shared key).
W_SAME_VALUE = 0.95
W_SAME_EMAIL = 0.9
W_SAME_PHONE = 0.85
W_NAME_CITY = 0.85
W_SAME_NAME = 0.55
W_VALUE_IN_PROPERTY = 0.6
W_EMAIL_DOMAIN = 0.45
W_SHARED_IDENTIFIER = 0.35
W_SHARED_VALUE = 0.2
W_SHARED_DATE = 0.15

# Reasons that, between two entities of the same type, mean "same thing".
_DUPLICATE_REASONS = frozenset({"same_value", "same_email", "same_phone", "name_city", "same_name"})

_PERSONISH = frozenset({EntityType.PERSON, EntityType.ORGANIZATION})
# Entity types whose value is an identifier that may also appear as a property elsewhere.
_IDENTIFIER_VALUE_TYPES = frozenset(
    {
        EntityType.USERNAME,
        EntityType.DOMAIN,
        EntityType.SUBDOMAIN,
        EntityType.URL,
        EntityType.IP_ADDRESS,
        EntityType.HASH,
        EntityType.SOCIAL_MEDIA,
        EntityType.AS_NUMBER,
        EntityType.NETWORK,
    }
)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_EMAIL_FIND_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_DATE_RE = re.compile(r"^\d{4}-\d{2}(-\d{2})?$")
_NON_ALNUM_RE = re.compile(r"[^0-9a-z]+")

_PHONE_KEY_HINTS = ("phone", "tel", "mobile", "gsm", "fax", "whatsapp")
_CITY_KEYS = frozenset({"city", "town", "ville", "locality", "address_city", "hometown", "residence", "location"})
_NAME_KEYS = frozenset({"name", "full_name", "fullname", "display_name"})
_IDENTIFIER_KEY_HINTS = (
    "email", "phone", "username", "handle", "user", "login", "url", "website", "site", "address",
    "iban", "siret", "siren", "vat", "ssn", "passport", "id_number", "license", "plate", "hash",
    "account", "profile", "domain", "ip",
)
# Properties that never identify anything (transform bookkeeping, styling).
_IGNORED_KEYS = frozenset(
    {
        "record_type", "type", "source", "confidence", "created_at", "updated_at", "accessed_at",
        "country", "country_code", "status", "category", "lat", "lon", "latitude", "longitude",
        "ttl", "port", "protocol", "strong",
    }
)
# Country calling codes for national-format numbers (default region FR).
_CALLING_CODES = {"FR": "33", "BE": "32", "CH": "41", "LU": "352", "DE": "49", "ES": "34",
                  "IT": "39", "GB": "44", "US": "1", "CA": "1", "NL": "31", "PT": "351"}
_NATIONAL_LENGTH = {"FR": 9, "BE": 9, "CH": 9, "ES": 9, "IT": 10, "GB": 10, "US": 10, "CA": 10,
                    "NL": 9, "PT": 9, "DE": 10, "LU": 9}

REASON_LABELS: dict[str, str] = {
    "same_value": "Same value",
    "same_email": "Same email",
    "same_phone": "Same phone",
    "name_city": "Same name and city",
    "same_name": "Same name",
    "value_in_property": "Value used as a property",
    "email_domain": "Email on this domain",
    "shared_property": "Shared property value",
}


# ── Normalisation ────────────────────────────────────────────────────────────


def fold(text: str) -> str:
    """Accent-insensitive, case-insensitive form: ``"  Hélène "`` -> ``"helene"``."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(stripped.casefold().split())


def normalize_email(value: str) -> str | None:
    """Lowercase + trim (+ ``mailto:``); ``None`` when not an email address."""
    raw = (value or "").strip().lower()
    if raw.startswith("mailto:"):
        raw = raw[7:]
    raw = raw.strip().rstrip(".")
    return raw if _EMAIL_RE.match(raw) else None


def normalize_phone(value: str, default_region: str = "FR") -> str | None:
    """Best-effort E.164 without external dependencies.

    ``+33 (0)6 12 34 56 78``, ``0033 6 12 34 56 78`` and ``06 12 34 56 78`` all give
    ``+33612345678``. National numbers (leading trunk ``0``) use ``default_region``.
    Returns ``None`` for strings with fewer than 6 digits.
    """
    raw = (value or "").strip()
    if not raw:
        return None
    raw = raw.replace("(0)", "")
    digits = "".join(ch for ch in raw if ch.isdigit())
    if len(digits) < 6:
        return None
    if raw.startswith("+"):
        return f"+{digits}" if 8 <= len(digits) <= 15 else None
    if digits.startswith("00"):
        rest = digits[2:]
        return f"+{rest}" if 8 <= len(rest) <= 15 else None
    region = default_region.upper()
    code = _CALLING_CODES.get(region)
    national = _NATIONAL_LENGTH.get(region)
    if code and digits.startswith("0") and not digits.startswith("00"):
        rest = digits[1:]
        if national is None or len(rest) == national:
            return f"+{code}{rest}"
    if code and national and len(digits) == national:
        return f"+{code}{digits}"
    if code and digits.startswith(code) and national and len(digits) == len(code) + national:
        return f"+{digits}"
    return digits  # unknown format: digits-only key (still matches the same string)


def name_key(value: str) -> str | None:
    """Token-sorted folded name (``"DUPONT  Jean"`` == ``"Jean Dupont"``); needs ≥ 2 tokens."""
    tokens = [t for t in _NON_ALNUM_RE.split(fold(value)) if t]
    if len(tokens) < 2:
        return None
    return " ".join(sorted(tokens))


def city_key(value: str) -> str | None:
    """First comma-separated part, folded: ``"Lyon, France"`` -> ``"lyon"``."""
    first = (value or "").split(",")[0]
    key = " ".join(t for t in _NON_ALNUM_RE.split(fold(first)) if t)
    return key or None


def value_key(value: Any) -> str | None:
    """Comparison key of a generic property value (``None`` when too short/not scalar)."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        text = str(value)
    elif isinstance(value, str):
        text = value
    else:
        return None
    key = fold(text).rstrip("/.")
    return key if len(key) >= 3 else None


def iter_properties(properties: dict[str, Any] | None, prefix: str = "") -> Iterator[tuple[str, Any]]:
    """Flatten nested properties into ``(dotted.key, scalar)`` pairs."""
    for key, value in (properties or {}).items():
        path = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            yield from iter_properties(value, path)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    yield from iter_properties(item, path)
                else:
                    yield path, item
        else:
            yield path, value


# ── Key extraction ───────────────────────────────────────────────────────────


@dataclass
class EntityKeys:
    emails: dict[str, str] = field(default_factory=dict)  # normalized -> where ("value" / prop key)
    phones: dict[str, str] = field(default_factory=dict)
    names: set[str] = field(default_factory=set)
    cities: set[str] = field(default_factory=set)
    values: dict[str, tuple[str, str]] = field(default_factory=dict)  # key -> (prop key, display)
    own_value: str | None = None  # identifier-type entity value (for value_in_property)


def _leaf(key: str) -> str:
    return key.rsplit(".", 1)[-1].lower()


def extract_keys(entity: Entity, linked_cities: Iterable[str] = (), default_region: str = "FR") -> EntityKeys:
    keys = EntityKeys()
    etype = entity.type if isinstance(entity.type, EntityType) else EntityType(entity.type)

    if etype == EntityType.EMAIL_ADDRESS:
        email = normalize_email(entity.value)
        if email:
            keys.emails[email] = "value"
    elif etype == EntityType.PHONE_NUMBER:
        phone = normalize_phone(entity.value, default_region)
        if phone:
            keys.phones[phone] = "value"
    elif etype in _PERSONISH:
        name = name_key(entity.value)
        if name:
            keys.names.add(name)
    if etype in _IDENTIFIER_VALUE_TYPES:
        keys.own_value = value_key(entity.value)

    for city in linked_cities:
        ck = city_key(city)
        if ck:
            keys.cities.add(ck)

    for key, raw in iter_properties(entity.properties):
        leaf = _leaf(key)
        if leaf in _IGNORED_KEYS:
            continue
        if isinstance(raw, str):
            found = [normalize_email(m) for m in _EMAIL_FIND_RE.findall(raw)]
            found = [e for e in found if e]
            for email in found:
                keys.emails.setdefault(email, key)
            if found:
                continue
            if any(h in leaf for h in _PHONE_KEY_HINTS):
                phone = normalize_phone(raw, default_region)
                if phone:
                    keys.phones.setdefault(phone, key)
                    continue
            if leaf in _CITY_KEYS:
                ck = city_key(raw)
                if ck:
                    keys.cities.add(ck)
                continue
            if leaf in _NAME_KEYS and etype in _PERSONISH:
                nk = name_key(raw)
                if nk:
                    keys.names.add(nk)
                continue
        elif isinstance(raw, (int, float)) and not isinstance(raw, bool) and any(h in leaf for h in _PHONE_KEY_HINTS):
            phone = normalize_phone(str(raw), default_region)
            if phone:
                keys.phones.setdefault(phone, key)
                continue
        vk = value_key(raw)
        if vk:
            keys.values.setdefault(vk, (key, str(raw)))
    return keys


def _shared_value_weight(prop_key: str, value: str) -> float:
    leaf = _leaf(prop_key)
    if _DATE_RE.match(value.strip()):
        return W_SHARED_DATE
    if any(h in leaf for h in _IDENTIFIER_KEY_HINTS):
        return W_SHARED_IDENTIFIER
    if len(value) >= 6 and any(ch.isdigit() for ch in value):
        return W_SHARED_IDENTIFIER
    return W_SHARED_VALUE


# ── Matching ─────────────────────────────────────────────────────────────────


@dataclass
class Reason:
    code: str
    label: str
    detail: str
    weight: float


@dataclass
class Match:
    entity_ids: tuple[UUID, UUID]
    reasons: list[Reason]
    score: float
    strong: bool
    kind: str  # "duplicate" | "link"
    connected: bool

    @property
    def pair_key(self) -> str:
        return pair_key(*self.entity_ids)


def pair_key(a: UUID, b: UUID) -> str:
    x, y = sorted((str(a), str(b)))
    return f"{x}:{y}"


def ordered_pair(a: UUID, b: UUID) -> tuple[UUID, UUID]:
    return (a, b) if str(a) <= str(b) else (b, a)


def combine(weights: Iterable[float]) -> float:
    """Independent evidence: ``1 - Π(1 - w)`` (0 for no evidence)."""
    remaining = 1.0
    for w in weights:
        remaining *= 1.0 - max(0.0, min(1.0, w))
    return round(1.0 - remaining, 4)


def _linked_cities(entities: dict[UUID, Entity], edges: Iterable[Edge]) -> dict[UUID, list[str]]:
    """Cities of Person/Organization entities from edges to Location entities."""
    out: dict[UUID, list[str]] = defaultdict(list)
    for edge in edges:
        a, b = entities.get(edge.source_id), entities.get(edge.target_id)
        if a is None or b is None:
            continue
        for x, y in ((a, b), (b, a)):
            if x.type in _PERSONISH and y.type == EntityType.LOCATION:
                out[x.id].append(y.value)
    return out


def find_matches(
    entities: Iterable[Entity],
    edges: Iterable[Edge] = (),
    *,
    min_score: float = DEFAULT_MIN_SCORE,
    dismissed: Iterable[str] = (),
    default_region: str = "FR",
) -> list[Match]:
    """Scored candidate pairs, best first. ``dismissed`` = pair keys to leave out."""
    by_id = {e.id: e for e in entities}
    edge_list = list(edges)
    cities = _linked_cities(by_id, edge_list)
    keys = {eid: extract_keys(e, cities.get(eid, ()), default_region) for eid, e in by_id.items()}
    connected = {pair_key(e.source_id, e.target_id) for e in edge_list}
    skip = set(dismissed)

    reasons: dict[tuple[UUID, UUID], dict[str, Reason]] = defaultdict(dict)

    def add(a: UUID, b: UUID, reason: Reason) -> None:
        if a == b:
            return
        pair = ordered_pair(a, b)
        slot = f"{reason.code}:{reason.detail}"
        current = reasons[pair].get(slot)
        if current is None or current.weight < reason.weight:
            reasons[pair][slot] = reason

    def blocks(index: dict[str, list[UUID]]) -> Iterator[tuple[str, list[UUID]]]:
        for key, ids in index.items():
            unique = list(dict.fromkeys(ids))
            if 2 <= len(unique) <= MAX_BLOCK:
                yield key, unique

    # 1. Same type + same normalized value (exact duplicates the dedupe missed).
    from ogi.services.normalize import normalize_value

    same_value: dict[str, list[UUID]] = defaultdict(list)
    for eid, e in by_id.items():
        # Multi-token Person/Organization names go through the name(+city) rule below,
        # so homonyms living in different cities are not reported.
        if e.type in _PERSONISH and keys[eid].names:
            continue
        norm = normalize_value(e.type, e.value)
        if norm:
            same_value[f"{e.type}|{norm}"].append(eid)
    for key, ids in blocks(same_value):
        for i, a in enumerate(ids):
            for b in ids[i + 1 :]:
                add(a, b, Reason("same_value", REASON_LABELS["same_value"], by_id[a].value, W_SAME_VALUE))

    # 2. Emails and phones (entity value or any property).
    for attr, code, weight in (("emails", "same_email", W_SAME_EMAIL), ("phones", "same_phone", W_SAME_PHONE)):
        index: dict[str, list[UUID]] = defaultdict(list)
        for eid, k in keys.items():
            for norm in getattr(k, attr):
                index[norm].append(eid)
        for norm, ids in blocks(index):
            for i, a in enumerate(ids):
                for b in ids[i + 1 :]:
                    add(a, b, Reason(code, REASON_LABELS[code], norm, weight))

    # 3. Names (+ city): same type only (Person/Organization).
    names: dict[str, list[UUID]] = defaultdict(list)
    for eid, k in keys.items():
        for nk in k.names:
            names[f"{by_id[eid].type}|{nk}"].append(eid)
    for _key, ids in blocks(names):
        for i, a in enumerate(ids):
            for b in ids[i + 1 :]:
                ca, cb = keys[a].cities, keys[b].cities
                shared_cities = ca & cb
                if shared_cities:
                    city = sorted(shared_cities)[0]
                    add(a, b, Reason("name_city", REASON_LABELS["name_city"],
                                     f"{by_id[a].value} · {city.title()}", W_NAME_CITY))
                elif ca and cb:
                    continue  # same name, different cities: homonyms
                else:
                    add(a, b, Reason("same_name", REASON_LABELS["same_name"], by_id[a].value, W_SAME_NAME))

    # 4. Identifier entity value used as a property value of another entity.
    values: dict[str, list[UUID]] = defaultdict(list)
    for eid, k in keys.items():
        for vk in k.values:
            values[vk].append(eid)
    for eid, k in keys.items():
        if not k.own_value:
            continue
        holders = [h for h in dict.fromkeys(values.get(k.own_value, [])) if h != eid]
        if len(holders) > MAX_BLOCK:
            continue
        for h in holders:
            prop, _display = keys[h].values[k.own_value]
            add(eid, h, Reason("value_in_property", REASON_LABELS["value_in_property"],
                               f"{prop} = {by_id[eid].value}", W_VALUE_IN_PROPERTY))

    # 5. EmailAddress whose domain is a Domain/Subdomain entity.
    domains: dict[str, list[UUID]] = defaultdict(list)
    for eid, e in by_id.items():
        if e.type in (EntityType.DOMAIN, EntityType.SUBDOMAIN):
            domains[fold(e.value).rstrip(".")].append(eid)
    for eid, e in by_id.items():
        if e.type != EntityType.EMAIL_ADDRESS:
            continue
        email = normalize_email(e.value)
        if not email:
            continue
        domain = email.split("@", 1)[1]
        for d in domains.get(domain, [])[:MAX_BLOCK]:
            add(eid, d, Reason("email_domain", REASON_LABELS["email_domain"], domain, W_EMAIL_DOMAIN))

    # 6. Other shared property values (not already used above).
    for vk, ids in blocks(values):
        for i, a in enumerate(ids):
            for b in ids[i + 1 :]:
                prop_a, display = keys[a].values[vk]
                prop_b, _ = keys[b].values[vk]
                prop = prop_a if prop_a == prop_b else f"{prop_a} / {prop_b}"
                add(a, b, Reason("shared_property", REASON_LABELS["shared_property"],
                                 f"{prop} = {display}", _shared_value_weight(prop_a, display)))

    matches: list[Match] = []
    for (a, b), found in reasons.items():
        key = pair_key(a, b)
        if key in skip:
            continue
        rs = sorted(found.values(), key=lambda r: -r.weight)
        score = combine(r.weight for r in rs)
        if score < min_score:
            continue
        ea, eb = by_id[a], by_id[b]
        duplicate = ea.type == eb.type and any(r.code in _DUPLICATE_REASONS for r in rs)
        matches.append(
            Match(
                entity_ids=(a, b),
                reasons=rs,
                score=score,
                strong=score >= STRONG_THRESHOLD,
                kind="duplicate" if duplicate else "link",
                connected=key in connected,
            )
        )
    matches.sort(key=lambda m: (-m.score, m.pair_key))
    return matches
