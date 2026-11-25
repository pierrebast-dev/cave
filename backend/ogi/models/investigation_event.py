"""Dated (and optionally located) facts of an investigation, shown on the timeline/map."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlmodel import DateTime, Field, SQLModel

from ogi.models.provenance import (
    DEFAULT_CONFIDENCE,
    Confidence,
    UUIDList,
    confidence_sa_type,
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class InvestigationEvent(SQLModel, table=True):
    __tablename__ = "investigation_events"

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    project_id: UUID = Field(foreign_key="projects.id", ondelete="CASCADE", index=True)
    title: str
    description: str = Field(default="", sa_type=sa.Text)
    occurred_at: datetime = Field(sa_type=DateTime(timezone=True))
    ends_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))
    entity_ids: list[UUID] = Field(default_factory=list, sa_type=UUIDList)
    lat: float | None = None
    lon: float | None = None
    location_label: str | None = None
    source_url: str = ""
    accessed_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))
    confidence: Confidence = Field(default=DEFAULT_CONFIDENCE, sa_type=confidence_sa_type())
    notes: str = ""
    created_at: datetime = Field(default_factory=_now, sa_type=DateTime(timezone=True))
    updated_at: datetime = Field(default_factory=_now, sa_type=DateTime(timezone=True))


class InvestigationEventCreate(SQLModel):
    title: str = Field(min_length=1)
    description: str = ""
    occurred_at: datetime = Field(description="ISO date or datetime (UTC assumed if naive)")
    ends_at: datetime | None = None
    entity_ids: list[UUID] = Field(default_factory=list)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    location_label: str | None = None
    source_url: str = ""
    accessed_at: datetime | None = None
    confidence: Confidence = DEFAULT_CONFIDENCE
    notes: str = ""


class InvestigationEventUpdate(SQLModel):
    title: str | None = None
    description: str | None = None
    occurred_at: datetime | None = None
    ends_at: datetime | None = None
    entity_ids: list[UUID] | None = None
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    location_label: str | None = None
    source_url: str | None = None
    accessed_at: datetime | None = None
    confidence: Confidence | None = None
    notes: str | None = None


class InvestigationEventRead(SQLModel):
    id: UUID
    project_id: UUID
    title: str
    description: str = ""
    occurred_at: datetime
    ends_at: datetime | None = None
    entity_ids: list[UUID] = Field(default_factory=list)
    lat: float | None = None
    lon: float | None = None
    location_label: str | None = None
    source_url: str = ""
    accessed_at: datetime | None = None
    confidence: Confidence
    notes: str = ""
    created_at: datetime
    updated_at: datetime
