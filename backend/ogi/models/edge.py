from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlmodel import Field, Column, JSON, DateTime

from ogi.models.provenance import ProvenanceColumns, ProvenanceCreate, ProvenanceUpdate


class Edge(ProvenanceColumns, table=True):
    __tablename__ = "edges"
    
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    source_id: UUID = Field(foreign_key="entities.id", ondelete="CASCADE")
    target_id: UUID = Field(foreign_key="entities.id", ondelete="CASCADE")
    label: str = ""
    weight: int = 1
    properties: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    bidirectional: bool = False
    source_transform: str = ""
    notes: str = Field(default="", sa_column_kwargs={"server_default": ""})
    project_id: UUID = Field(foreign_key="projects.id", ondelete="CASCADE")
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True)))


class EdgeCreate(ProvenanceCreate):
    source_id: UUID
    target_id: UUID
    label: str = ""
    weight: int = 1
    properties: dict[str, Any] = Field(default_factory=dict)
    bidirectional: bool = False
    source_transform: str = ""
    notes: str = ""


class EdgeUpdate(ProvenanceUpdate):
    label: str | None = None
    weight: int | None = None
    properties: dict[str, Any] | None = None
    bidirectional: bool | None = None
    notes: str | None = None
