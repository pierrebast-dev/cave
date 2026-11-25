"""Markdown notes attached to an investigation, an entity or a relationship."""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlmodel import DateTime, Field, SQLModel


class NoteAuthor(str, Enum):
    AGENT = "agent"
    HUMAN = "human"


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Note(SQLModel, table=True):
    __tablename__ = "notes"

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    project_id: UUID = Field(foreign_key="projects.id", ondelete="CASCADE", index=True)
    body: str = Field(default="", sa_type=sa.Text)
    entity_id: UUID | None = Field(
        default=None, foreign_key="entities.id", ondelete="CASCADE", index=True
    )
    relationship_id: UUID | None = Field(
        default=None, foreign_key="edges.id", ondelete="CASCADE", index=True
    )
    author: NoteAuthor = Field(
        default=NoteAuthor.AGENT,
        sa_type=sa.Enum(
            NoteAuthor,
            name="noteauthor",
            native_enum=False,
            create_constraint=False,
            length=16,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
    )
    created_at: datetime = Field(default_factory=_now, sa_type=DateTime(timezone=True))
    updated_at: datetime = Field(default_factory=_now, sa_type=DateTime(timezone=True))


class NoteCreate(SQLModel):
    body: str = Field(min_length=1, description="Markdown body")
    entity_id: UUID | None = Field(default=None, description="Attach to an entity")
    relationship_id: UUID | None = Field(default=None, description="Attach to a relationship")
    author: NoteAuthor = NoteAuthor.AGENT


class NoteUpdate(SQLModel):
    body: str | None = None
    entity_id: UUID | None = None
    relationship_id: UUID | None = None
    author: NoteAuthor | None = None


class NoteRead(SQLModel):
    id: UUID
    project_id: UUID
    body: str
    entity_id: UUID | None = None
    relationship_id: UUID | None = None
    author: NoteAuthor
    created_at: datetime
    updated_at: datetime
