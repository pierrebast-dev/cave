"""Sources (web pages, documents...) cited by entities and relationships."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlmodel import DateTime, Field, SQLModel


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Source(SQLModel, table=True):
    __tablename__ = "sources"
    __table_args__ = (
        sa.UniqueConstraint("project_id", "normalized_url", name="uq_sources_project_normalized_url"),
    )

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    project_id: UUID = Field(foreign_key="projects.id", ondelete="CASCADE", index=True)
    url: str
    normalized_url: str
    title: str = ""
    publisher: str = ""
    accessed_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))
    notes: str = ""
    created_at: datetime = Field(default_factory=_now, sa_type=DateTime(timezone=True))


class SourceCreate(SQLModel):
    url: str = Field(min_length=1)
    title: str = ""
    publisher: str = ""
    accessed_at: datetime | None = None
    notes: str = ""


class SourceUpdate(SQLModel):
    url: str | None = None
    title: str | None = None
    publisher: str | None = None
    accessed_at: datetime | None = None
    notes: str | None = None


class SourceRead(SQLModel):
    id: UUID
    project_id: UUID
    url: str
    title: str = ""
    publisher: str = ""
    accessed_at: datetime | None = None
    notes: str = ""
    created_at: datetime
    linked_entity_ids: list[UUID] = Field(default_factory=list)
    linked_relationship_ids: list[UUID] = Field(default_factory=list)
