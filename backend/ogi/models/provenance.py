"""Provenance and confidence fields shared by entities and relationships (edges).

Every node and link of an investigation carries *where it comes from* and *how
sure we are about it*. The fields are declared once here and mixed into the
``entities`` / ``edges`` tables and into their create/update schemas.
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.types import TypeDecorator
from sqlmodel import DateTime, Field, SQLModel


class Confidence(str, Enum):
    """Analyst / agent certainty, from strongest to weakest."""

    CONFIRMED = "confirmed"
    PROBABLE = "probable"
    PLAUSIBLE = "plausible"
    SPECULATIVE = "speculative"


CONFIDENCE_RANK: dict[Confidence, int] = {
    Confidence.SPECULATIVE: 0,
    Confidence.PLAUSIBLE: 1,
    Confidence.PROBABLE: 2,
    Confidence.CONFIRMED: 3,
}

DEFAULT_CONFIDENCE = Confidence.PLAUSIBLE


def as_confidence(value: Confidence | str | None) -> Confidence:
    """Coerce a stored/raw value to :class:`Confidence` (default ``plausible``)."""
    if value is None:
        return DEFAULT_CONFIDENCE
    if isinstance(value, Confidence):
        return value
    try:
        return Confidence(str(value).strip().lower())
    except ValueError:
        return DEFAULT_CONFIDENCE


def confidence_rank(value: Confidence | str | None) -> int:
    return CONFIDENCE_RANK[as_confidence(value)]


def higher_confidence(a: Confidence | str | None, b: Confidence | str | None) -> Confidence:
    """Return the stronger of two confidence levels (confirmed > probable > plausible > speculative)."""
    ca, cb = as_confidence(a), as_confidence(b)
    return ca if CONFIDENCE_RANK[ca] >= CONFIDENCE_RANK[cb] else cb


def utc(value: datetime | None) -> datetime | None:
    """Normalize a datetime to aware UTC (naive values are assumed to be UTC)."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UUIDList(TypeDecorator):
    """JSON array of UUIDs (stored as strings, read back as :class:`uuid.UUID`)."""

    impl = sa.JSON
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        if value is None:
            return []
        return [str(item) for item in value]

    def process_result_value(self, value: Any, dialect: Any) -> Any:
        if value is None:
            return []
        out: list[UUID] = []
        for item in value:
            try:
                out.append(item if isinstance(item, UUID) else UUID(str(item)))
            except (TypeError, ValueError):
                continue
        return out


def confidence_sa_type() -> sa.Enum:
    """Non-native enum (VARCHAR) so PostgreSQL needs no CREATE TYPE."""
    return sa.Enum(
        Confidence,
        name="confidence",
        native_enum=False,
        create_constraint=False,
        length=16,
        values_callable=lambda enum_cls: [member.value for member in enum_cls],
    )


class ProvenanceColumns(SQLModel):
    """Table mixin: provenance columns with server defaults so existing rows stay valid."""

    confidence: Confidence = Field(
        default=DEFAULT_CONFIDENCE,
        sa_type=confidence_sa_type(),
        sa_column_kwargs={"server_default": DEFAULT_CONFIDENCE.value},
    )
    source_url: str = Field(default="", sa_column_kwargs={"server_default": ""})
    accessed_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))
    source_ids: list[UUID] = Field(
        default_factory=list,
        sa_type=UUIDList,
        sa_column_kwargs={"server_default": "[]"},
    )


class ProvenanceCreate(SQLModel):
    """Create-schema mixin (all optional with defaults, so older clients are unaffected)."""

    confidence: Confidence = Field(
        default=DEFAULT_CONFIDENCE,
        description="confirmed > probable > plausible > speculative",
    )
    source_url: str = Field(default="", description="Primary source URL; upserts a Source record")
    accessed_at: datetime | None = Field(default=None, description="When the source was consulted")
    source_ids: list[UUID] = Field(default_factory=list, description="Linked Source ids")


class ProvenanceUpdate(SQLModel):
    confidence: Confidence | None = None
    source_url: str | None = None
    accessed_at: datetime | None = None
    source_ids: list[UUID] | None = None
