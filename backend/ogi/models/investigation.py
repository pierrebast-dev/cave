"""Request/response schemas of the agent-facing API (investigations, bulk, summary, export)."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

from ogi.models.cluster import ClusterRead, normalize_color, normalize_name
from ogi.models.edge import Edge
from ogi.models.entity import Entity, EntityType
from ogi.models.investigation_event import InvestigationEventRead
from ogi.models.note import NoteAuthor, NoteRead
from ogi.models.provenance import Confidence
from ogi.models.source import SourceRead

AGENT_DOC_FORMAT = "ogi-agent/v1"

MAX_BULK_ENTITIES = 5000
MAX_BULK_RELATIONSHIPS = 10000

# ---------------------------------------------------------------------------
# Investigations
# ---------------------------------------------------------------------------


class InvestigationCounts(BaseModel):
    entities: int = 0
    relationships: int = 0
    notes: int = 0
    sources: int = 0
    events: int = 0


class SummaryCounts(InvestigationCounts):
    """Summary counts: investigation counts plus clusters (docs/STEP4-SPEC.md §1)."""

    clusters: int = 0


class InvestigationRead(BaseModel):
    id: UUID
    name: str
    description: str = ""
    created_at: datetime
    updated_at: datetime
    counts: InvestigationCounts = Field(default_factory=InvestigationCounts)


class InvestigationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""

    model_config = ConfigDict(
        json_schema_extra={"examples": [{"name": "ACME leak", "description": "Who is behind acme-leak.net?"}]}
    )


class InvestigationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None


class InvestigationRef(BaseModel):
    id: UUID | None = None
    name: str = ""
    description: str = ""


# ---------------------------------------------------------------------------
# Bulk upsert (§4) — also accepts the canonical export document (§3)
# ---------------------------------------------------------------------------

_BULK_ITEM_CONFIG = ConfigDict(extra="ignore", populate_by_name=True)


class BulkEntity(BaseModel):
    """An entity to create or merge. ``ref`` (or an exported ``id``) is a client-side handle."""

    model_config = _BULK_ITEM_CONFIG

    ref: str | None = Field(default=None, description="Client-side handle usable in this payload")
    id: str | None = Field(default=None, description="Exported id; acts as a ref")
    type: EntityType
    value: str = Field(min_length=1)
    properties: dict[str, Any] | None = None
    icon: str | None = None
    weight: int | None = None
    notes: str | None = None
    tags: list[str] | None = None
    source: str | None = None
    origin_source: str | None = None
    confidence: Confidence | None = None
    source_url: str | None = None
    accessed_at: datetime | None = None
    source_ids: list[str] | None = Field(
        default=None, description="Existing Source UUIDs or refs/ids of `sources` items"
    )


class BulkRelationship(BaseModel):
    model_config = _BULK_ITEM_CONFIG

    ref: str | None = None
    id: str | None = None
    source: str = Field(
        validation_alias=AliasChoices("source", "source_id"),
        description="Entity ref from this payload or existing entity UUID",
    )
    target: str = Field(validation_alias=AliasChoices("target", "target_id"))
    label: str = ""
    weight: int | None = None
    properties: dict[str, Any] | None = None
    bidirectional: bool | None = None
    source_transform: str | None = None
    notes: str | None = None
    confidence: Confidence | None = None
    source_url: str | None = None
    accessed_at: datetime | None = None
    source_ids: list[str] | None = None


class BulkNote(BaseModel):
    model_config = _BULK_ITEM_CONFIG

    entity: str | None = Field(default=None, validation_alias=AliasChoices("entity", "entity_id"))
    relationship: str | None = Field(
        default=None, validation_alias=AliasChoices("relationship", "relationship_id")
    )
    body: str = Field(min_length=1)
    author: NoteAuthor = NoteAuthor.AGENT


class BulkSource(BaseModel):
    model_config = _BULK_ITEM_CONFIG

    ref: str | None = None
    id: str | None = None
    url: str = Field(min_length=1)
    title: str = ""
    publisher: str = ""
    accessed_at: datetime | None = None
    notes: str = ""


class BulkEvent(BaseModel):
    model_config = _BULK_ITEM_CONFIG

    ref: str | None = None
    id: str | None = None
    title: str = Field(min_length=1)
    description: str = ""
    occurred_at: datetime
    ends_at: datetime | None = None
    entities: list[str] = Field(
        default_factory=list, validation_alias=AliasChoices("entities", "entity_ids")
    )
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    location_label: str | None = None
    source_url: str = ""
    accessed_at: datetime | None = None
    confidence: Confidence = Confidence.PLAUSIBLE
    notes: str = ""


class BulkCluster(BaseModel):
    """A cluster matched by name (case-insensitive); members are merged into it."""

    model_config = _BULK_ITEM_CONFIG

    name: str = Field(min_length=1)
    color: str | None = Field(default=None, description="#RRGGBB; default #8E8E93 on create")
    collapsed: bool | None = None
    notes: str | None = None
    entities: list[str] = Field(
        default_factory=list,
        validation_alias=AliasChoices("entities", "entity_ids"),
        description="Entity refs from this payload or existing entity UUIDs",
    )

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str) -> str:
        return normalize_name(v)

    @field_validator("color")
    @classmethod
    def _check_color(cls, v: str | None) -> str | None:
        return None if v is None else normalize_color(v)


BULK_EXAMPLE: dict[str, Any] = {
    "entities": [
        {
            "ref": "p1",
            "type": "Person",
            "value": "Jean Dupont",
            "confidence": "probable",
            "source_url": "https://example.org/article",
            "properties": {"city": "Lyon"},
        },
        {"ref": "o1", "type": "Organization", "value": "ACME SA"},
    ],
    "relationships": [
        {"source": "p1", "target": "o1", "label": "works_at", "confidence": "plausible"}
    ],
    "notes": [{"entity": "p1", "body": "Found via press article"}],
    "sources": [{"url": "https://example.org/article", "title": "Press article"}],
    "events": [{"title": "Joined company", "occurred_at": "2019-03-01", "entities": ["p1"]}],
    "merge": "fill",
}


class BulkRequest(BaseModel):
    """Bulk upsert payload. The canonical export document (`format: ogi-agent/v1`) is accepted as-is."""

    model_config = ConfigDict(
        extra="ignore", json_schema_extra={"examples": [BULK_EXAMPLE]}
    )

    format: str | None = Field(default=None, description="'ogi-agent/v1' for export documents")
    entities: list[BulkEntity] = Field(default_factory=list)
    relationships: list[BulkRelationship] = Field(default_factory=list)
    notes: list[BulkNote] = Field(default_factory=list)
    sources: list[BulkSource] = Field(default_factory=list)
    events: list[BulkEvent] = Field(default_factory=list)
    clusters: list[BulkCluster] = Field(
        default_factory=list, description="Matched by name (case-insensitive); members merged"
    )
    merge: Literal["fill", "overwrite", "skip"] = Field(
        default="fill",
        description="fill = complete existing items; overwrite = given fields win; skip = leave existing untouched",
    )


class BulkCreated(BaseModel):
    entities: int = 0
    relationships: int = 0
    notes: int = 0
    sources: int = 0
    events: int = 0


class BulkUpdated(BaseModel):
    entities: int = 0
    relationships: int = 0


class BulkResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "investigation_id": "6f1c2b9e-0000-4000-8000-000000000000",
                    "created": {"entities": 2, "relationships": 1, "notes": 1, "sources": 1, "events": 1},
                    "updated": {"entities": 0, "relationships": 0},
                    "refs": {"p1": "0b6e...", "o1": "9a2f..."},
                    "entity_ids": ["0b6e...", "9a2f..."],
                    "relationship_ids": ["c1d2..."],
                }
            ]
        }
    )

    investigation_id: UUID
    created: BulkCreated = Field(default_factory=BulkCreated)
    updated: BulkUpdated = Field(default_factory=BulkUpdated)
    refs: dict[str, UUID] = Field(default_factory=dict)
    entity_ids: list[UUID] = Field(default_factory=list)
    relationship_ids: list[UUID] = Field(default_factory=list)


class BulkErrorDetail(BaseModel):
    kind: str
    index: int | None = None
    message: str


# ---------------------------------------------------------------------------
# Summary (§5)
# ---------------------------------------------------------------------------


class ConfidenceHistogram(BaseModel):
    confirmed: int = 0
    probable: int = 0
    plausible: int = 0
    speculative: int = 0


class ConfidenceSummary(BaseModel):
    entities: ConfidenceHistogram = Field(default_factory=ConfidenceHistogram)
    relationships: ConfidenceHistogram = Field(default_factory=ConfidenceHistogram)


class HubItem(BaseModel):
    id: UUID
    type: str
    value: str
    degree: int


class ComponentsSummary(BaseModel):
    count: int = 0
    largest_size: int = 0
    isolated_entity_ids: list[UUID] = Field(default_factory=list)


class ToVerifyItem(BaseModel):
    id: UUID
    type: str
    value: str
    confidence: Confidence


class TimelineSpan(BaseModel):
    count: int = 0
    first: datetime | None = None
    last: datetime | None = None


class RecentEntity(BaseModel):
    id: UUID
    type: str
    value: str
    created_at: datetime | None = None


class InvestigationSummary(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "investigation": {"id": "6f1c...", "name": "ACME leak", "description": ""},
                    "counts": {"entities": 3, "relationships": 2, "notes": 1, "sources": 1, "events": 1, "clusters": 0},
                    "entities_by_type": {"Person": 1, "Organization": 1, "Domain": 1},
                    "confidence": {
                        "entities": {"confirmed": 0, "probable": 1, "plausible": 2, "speculative": 0},
                        "relationships": {"confirmed": 0, "probable": 0, "plausible": 2, "speculative": 0},
                    },
                    "hubs": [{"id": "0b6e...", "type": "Organization", "value": "ACME SA", "degree": 2}],
                    "components": {"count": 1, "largest_size": 3, "isolated_entity_ids": []},
                    "to_verify": [{"id": "9a2f...", "type": "Domain", "value": "acme.example", "confidence": "plausible"}],
                    "unsourced_entities": 2,
                    "timeline": {"count": 1, "first": "2019-03-01T00:00:00Z", "last": "2019-03-01T00:00:00Z"},
                    "recent_entities": [{"id": "9a2f...", "type": "Domain", "value": "acme.example", "created_at": "2026-11-24T18:00:00Z"}],
                    "digest": "# ACME leak\n\n**3 entities**, 2 relationships ...",
                }
            ]
        }
    )

    investigation: InvestigationRef
    counts: SummaryCounts
    entities_by_type: dict[str, int] = Field(default_factory=dict)
    confidence: ConfidenceSummary = Field(default_factory=ConfidenceSummary)
    hubs: list[HubItem] = Field(default_factory=list)
    components: ComponentsSummary = Field(default_factory=ComponentsSummary)
    to_verify: list[ToVerifyItem] = Field(default_factory=list)
    unsourced_entities: int = 0
    timeline: TimelineSpan = Field(default_factory=TimelineSpan)
    recent_entities: list[RecentEntity] = Field(default_factory=list)
    digest: str = ""


# ---------------------------------------------------------------------------
# Canonical export document (§3)
# ---------------------------------------------------------------------------


class ExportDocument(BaseModel):
    format: str = AGENT_DOC_FORMAT
    exported_at: datetime
    investigation: InvestigationRef
    entities: list[Entity] = Field(default_factory=list)
    relationships: list[Edge] = Field(default_factory=list)
    notes: list[NoteRead] = Field(default_factory=list)
    sources: list[SourceRead] = Field(default_factory=list)
    events: list[InvestigationEventRead] = Field(default_factory=list)
    clusters: list[ClusterRead] = Field(default_factory=list)
