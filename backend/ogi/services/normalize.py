"""Value normalization rules used for deduplication (API spec §4) and source URLs."""
from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

from ogi.models.entity import EntityType

_WS_RE = re.compile(r"\s+")

# Types whose values are host names / addresses: a trailing dot or slash is not significant.
_TRAILING_STRIP_TYPES: frozenset[EntityType] = frozenset(
    {EntityType.EMAIL_ADDRESS, EntityType.DOMAIN, EntityType.SUBDOMAIN, EntityType.URL}
)


def collapse_ws(value: str) -> str:
    """Trim and collapse every whitespace run to a single space."""
    return _WS_RE.sub(" ", value or "").strip()


def normalize_phone(value: str) -> str:
    """Keep digits and a leading ``+``: ``+33 6 12-34.56.78`` -> ``+33612345678``."""
    raw = (value or "").strip()
    digits = "".join(ch for ch in raw if ch.isdigit())
    return f"+{digits}" if raw.startswith("+") else digits


def normalize_value(entity_type: EntityType | str, value: str) -> str:
    """Canonical comparison key of an entity value.

    trim + collapse whitespace + casefold; EmailAddress/Domain/Subdomain/URL also strip
    trailing dots/slashes; PhoneNumber keeps only digits and a leading ``+``.
    """
    try:
        etype = entity_type if isinstance(entity_type, EntityType) else EntityType(entity_type)
    except ValueError:
        etype = None
    if etype == EntityType.PHONE_NUMBER:
        return normalize_phone(value)
    normalized = collapse_ws(value).casefold()
    if etype in _TRAILING_STRIP_TYPES:
        normalized = normalized.rstrip("./")
    return normalized


def normalize_label(label: str) -> str:
    """Relationship label comparison key (casefold + whitespace collapse)."""
    return collapse_ws(label).casefold()


def normalize_url(url: str) -> str:
    """Canonical key of a source URL.

    Lowercases scheme and host, drops the fragment and strips the trailing slash.
    Path and query keep their case (they are case-sensitive on most servers).
    """
    raw = (url or "").strip()
    if not raw:
        return ""
    has_scheme = "://" in raw
    parts = urlsplit(raw if has_scheme else f"//{raw}")
    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()
    path = parts.path.rstrip("/")
    normalized = urlunsplit((scheme, netloc, path, parts.query, ""))
    if not has_scheme and normalized.startswith("//"):
        normalized = normalized[2:]
    return normalized.rstrip("/")
