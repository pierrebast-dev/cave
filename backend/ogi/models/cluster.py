"""Named, coloured groups of entities inside one investigation (docs/STEP4-SPEC.md §1).

An entity belongs to at most one cluster of its investigation; the rule is
enforced by :mod:`ogi.services.clusters`.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from uuid import UUID, uuid4

import sqlalchemy as sa
from pydantic import field_validator
from sqlmodel import DateTime, Field, SQLModel

from ogi.models.provenance import UUIDList

DEFAULT_CLUSTER_COLOR = "#8E8E93"
CLUSTER_NAME_MAX = 120
_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def normalize_color(value: str) -> str:
    value = (value or "").strip()
    if not _COLOR_RE.match(value):
        raise ValueError("color must be #RRGGBB")
    return value.upper()


def normalize_name(value: str) -> str:
    value = " ".join((value or "").split())
    if not value:
        raise ValueError("name must not be empty")
    if len(value) > CLUSTER_NAME_MAX:
        raise ValueError(f"name must be at most {CLUSTER_NAME_MAX} characters")
    return value


class Cluster(SQLModel, table=True):
    __tablename__ = "clusters"

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    project_id: UUID = Field(foreign_key="projects.id", ondelete="CASCADE", index=True)
    name: str = Field(max_length=CLUSTER_NAME_MAX)
    color: str = Field(default=DEFAULT_CLUSTER_COLOR, sa_column_kwargs={"server_default": DEFAULT_CLUSTER_COLOR})
    collapsed: bool = Field(default=False, sa_column_kwargs={"server_default": sa.false()})
    entity_ids: list[UUID] = Field(
        default_factory=list, sa_type=UUIDList, sa_column_kwargs={"server_default": "[]"}
    )
    notes: str = Field(default="", sa_type=sa.Text, sa_column_kwargs={"server_default": ""})
    created_at: datetime = Field(default_factory=_now, sa_type=DateTime(timezone=True))
    updated_at: datetime = Field(default_factory=_now, sa_type=DateTime(timezone=True))


class ClusterCreate(SQLModel):
    name: str = Field(min_length=1, max_length=CLUSTER_NAME_MAX, description="Unique per investigation (case-insensitive)")
    color: str = Field(default=DEFAULT_CLUSTER_COLOR, description="#RRGGBB (stored upper-case)")
    entity_ids: list[UUID] = Field(default_factory=list, description="Members; moved out of other clusters")
    collapsed: bool = False
    notes: str = ""

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str) -> str:
        return normalize_name(v)

    @field_validator("color")
    @classmethod
    def _check_color(cls, v: str) -> str:
        return normalize_color(v)


class ClusterUpdate(SQLModel):
    name: str | None = Field(default=None, min_length=1, max_length=CLUSTER_NAME_MAX)
    color: str | None = None
    collapsed: bool | None = None
    notes: str | None = None
    entity_ids: list[UUID] | None = Field(default=None, description="Replaces the member list")

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str | None) -> str | None:
        return None if v is None else normalize_name(v)

    @field_validator("color")
    @classmethod
    def _check_color(cls, v: str | None) -> str | None:
        return None if v is None else normalize_color(v)


class ClusterMembers(SQLModel):
    entity_ids: list[UUID] = Field(default_factory=list)


class ClusterRead(SQLModel):
    id: UUID
    project_id: UUID
    name: str
    color: str
    collapsed: bool = False
    entity_ids: list[UUID] = Field(default_factory=list)
    notes: str = ""
    created_at: datetime
    updated_at: datetime
