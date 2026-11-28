"""Entity resolution API shapes + dismissed pairs (docs/STEP6-SPEC.md §1)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlmodel import DateTime, Field, SQLModel

from ogi.models.entity import Entity


def _now() -> datetime:
    return datetime.now(timezone.utc)


class ResolutionDismissal(SQLModel, table=True):
    """A candidate pair the analyst marked as "not a match" (hidden from later scans)."""

    __tablename__ = "resolution_dismissals"
    __table_args__ = (sa.UniqueConstraint("project_id", "pair_key", name="uq_resolution_dismissals_pair"),)

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    project_id: UUID = Field(foreign_key="projects.id", ondelete="CASCADE", index=True)
    # "<smaller uuid>:<larger uuid>" (canonical string form, order-independent)
    pair_key: str = Field(max_length=80)
    created_at: datetime = Field(default_factory=_now, sa_type=DateTime(timezone=True))


class MatchReason(SQLModel):
    code: str = Field(description="same_value | same_email | same_phone | name_city | same_name | "
                                  "value_in_property | email_domain | shared_property")
    label: str
    detail: str
    weight: float


class MatchEntity(SQLModel):
    id: UUID
    type: str
    value: str


class MatchRead(SQLModel):
    pair_key: str
    entity_ids: list[UUID]
    entities: list[MatchEntity]
    score: float = Field(ge=0, le=1)
    strong: bool
    kind: Literal["duplicate", "link"]
    connected: bool = Field(description="An edge already links the two entities")
    reasons: list[MatchReason]


class MatchList(SQLModel):
    matches: list[MatchRead]
    total: int
    entity_count: int
    strong_threshold: float
    dismissed_count: int


class DismissRequest(SQLModel):
    entity_ids: list[UUID] = Field(min_length=2, max_length=2)


class MergeRequest(SQLModel):
    keep_id: UUID = Field(description="Entity that survives")
    merge_ids: list[UUID] = Field(min_length=1, max_length=50, description="Entities folded into keep_id, then deleted")


class MergeResponse(SQLModel):
    entity: Entity
    merged_ids: list[UUID]
    relationships_moved: int
    relationships_removed: list[UUID]
    notes_moved: int
