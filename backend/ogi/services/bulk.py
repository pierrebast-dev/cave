"""Bulk upsert of an investigation graph (API spec §4).

Two phases:

1. **validate** the whole payload without touching the database state
   (limits, refs, UUIDs that must exist in the investigation, duplicate refs);
   every problem is collected as ``{kind, index, message}``.
2. **write** everything in one transaction (single commit at the end, rollback
   on any failure), so a bad payload never leaves a half-written graph.

The same service backs ``POST /investigations/{iid}/entities/bulk``, the
single-item agent POST routes, and JSON import of ``ogi-agent/v1`` documents.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from ogi.models.cluster import DEFAULT_CLUSTER_COLOR, Cluster
from ogi.models.edge import Edge
from ogi.models.entity import Entity
from ogi.models.investigation import (
    MAX_BULK_ENTITIES,
    MAX_BULK_RELATIONSHIPS,
    BulkCreated,
    BulkEntity,
    BulkErrorDetail,
    BulkEvent,
    BulkRelationship,
    BulkRequest,
    BulkResponse,
    BulkSource,
    BulkUpdated,
)
from ogi.models.investigation_event import InvestigationEvent
from ogi.models.note import Note
from ogi.models.provenance import (
    DEFAULT_CONFIDENCE,
    higher_confidence,
    utc,
    utcnow,
)
from ogi.models.source import Source
from ogi.services import clusters as cluster_svc
from ogi.services.normalize import collapse_ws, normalize_label, normalize_url, normalize_value
from ogi.services.provenance import ProvenanceService, add_source_id

MAX_BULK_NOTES = 10000
MAX_BULK_SOURCES = 10000
MAX_BULK_EVENTS = 10000
MAX_BULK_CLUSTERS = 1000

MergeMode = str  # "fill" | "overwrite" | "skip"


class BulkValidationError(Exception):
    """Raised when a bulk payload is rejected; nothing has been written."""

    def __init__(self, details: list[BulkErrorDetail]) -> None:
        super().__init__(f"{len(details)} bulk validation error(s)")
        self.details = details

    def as_payload(self) -> list[dict[str, Any]]:
        return [d.model_dump() for d in self.details]


@dataclass
class BulkOutcome:
    response: BulkResponse
    entities: list[Entity] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)


def _as_uuid(value: str | None) -> UUID | None:
    if value is None:
        return None
    try:
        return UUID(str(value).strip())
    except (TypeError, ValueError):
        return None


def _item_refs(item: Any) -> list[str]:
    """Handles under which an item can be referenced: its ``ref`` and its exported ``id``."""
    out: list[str] = []
    for handle in (getattr(item, "ref", None), getattr(item, "id", None)):
        if handle is not None and str(handle).strip() and str(handle).strip() not in out:
            out.append(str(handle).strip())
    return out


def _append_text(existing: str, extra: str) -> str:
    extra = (extra or "").strip()
    if not extra or extra in (existing or ""):
        return existing or ""
    if not (existing or "").strip():
        return extra
    return f"{existing.rstrip()}\n\n{extra}"


class BulkService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.provenance = ProvenanceService(session)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def apply(self, project_id: UUID, request: BulkRequest) -> BulkOutcome:
        """Validate then write ``request`` atomically. Raises :class:`BulkValidationError`."""
        state = await self._load_state(project_id)
        self._validate(request, state)
        try:
            outcome = await self._write(project_id, request, state)
            await self.session.commit()
        except BulkValidationError:
            await self.session.rollback()
            raise
        except SQLAlchemyError as exc:
            await self.session.rollback()
            raise BulkValidationError(
                [BulkErrorDetail(kind="database", index=None, message=str(exc.__cause__ or exc))]
            ) from exc
        except Exception:
            await self.session.rollback()
            raise
        for entity in outcome.entities:
            await self.session.refresh(entity)
        for edge in outcome.edges:
            await self.session.refresh(edge)
        return outcome

    # ------------------------------------------------------------------
    # State
    # ------------------------------------------------------------------

    async def _load_state(self, project_id: UUID) -> "_State":
        state = _State()
        entities = (
            await self.session.execute(
                select(Entity).where(Entity.project_id == project_id).order_by(Entity.created_at)
            )
        ).scalars().all()
        for entity in entities:
            state.entity_ids.add(entity.id)
            state.entities_by_key.setdefault((entity.type.value, normalize_value(entity.type, entity.value)), entity)
        edges = (
            await self.session.execute(
                select(Edge).where(Edge.project_id == project_id).order_by(Edge.created_at)
            )
        ).scalars().all()
        for edge in edges:
            state.edge_ids.add(edge.id)
            state.edges_by_key.setdefault((edge.source_id, edge.target_id, normalize_label(edge.label)), edge)
        source_ids = (
            await self.session.execute(select(Source.id).where(Source.project_id == project_id))
        ).scalars().all()
        state.source_ids.update(source_ids)
        events = (
            await self.session.execute(
                select(InvestigationEvent).where(InvestigationEvent.project_id == project_id)
            )
        ).scalars().all()
        for event in events:
            state.events_by_key.setdefault(self._event_key(event.title, event.occurred_at), event)
        notes = (
            await self.session.execute(select(Note).where(Note.project_id == project_id))
        ).scalars().all()
        for note in notes:
            state.note_keys.add((note.entity_id, note.relationship_id, note.body.strip()))
        return state

    @staticmethod
    def _event_key(title: str, occurred_at: datetime) -> tuple[str, str]:
        moment = utc(occurred_at)
        return (normalize_label(title), moment.isoformat() if moment else "")

    # ------------------------------------------------------------------
    # Phase 1: validation (no writes)
    # ------------------------------------------------------------------

    def _validate(self, req: BulkRequest, state: "_State") -> None:
        errors: list[BulkErrorDetail] = []

        def err(kind: str, index: int | None, message: str) -> None:
            errors.append(BulkErrorDetail(kind=kind, index=index, message=message))

        limits = (
            ("entities", len(req.entities), MAX_BULK_ENTITIES),
            ("relationships", len(req.relationships), MAX_BULK_RELATIONSHIPS),
            ("notes", len(req.notes), MAX_BULK_NOTES),
            ("sources", len(req.sources), MAX_BULK_SOURCES),
            ("events", len(req.events), MAX_BULK_EVENTS),
            ("clusters", len(req.clusters), MAX_BULK_CLUSTERS),
        )
        for name, count, limit in limits:
            if count > limit:
                err("limit", None, f"Too many {name}: {count} > {limit} per call")
        if errors:
            raise BulkValidationError(errors)

        # Sources
        source_refs: set[str] = set()
        for i, src in enumerate(req.sources):
            if not normalize_url(src.url):
                err("source", i, "url is empty")
            for handle in _item_refs(src):
                if handle in source_refs:
                    err("source", i, f"duplicate source ref '{handle}'")
                source_refs.add(handle)

        def check_source_ids(kind: str, index: int, values: list[str] | None) -> None:
            for raw in values or []:
                if str(raw).strip() in source_refs:
                    continue
                uid = _as_uuid(raw)
                if uid is None or uid not in state.source_ids:
                    err(kind, index, f"unknown source reference '{raw}'")

        # Entities
        entity_refs: set[str] = set()
        for i, ent in enumerate(req.entities):
            if not collapse_ws(ent.value):
                err("entity", i, "value is empty")
            for handle in _item_refs(ent):
                if handle in entity_refs:
                    err("entity", i, f"duplicate entity ref '{handle}'")
                entity_refs.add(handle)
            check_source_ids("entity", i, ent.source_ids)

        def entity_known(raw: str | None) -> bool:
            if raw is None:
                return False
            if str(raw).strip() in entity_refs:
                return True
            uid = _as_uuid(raw)
            return uid is not None and uid in state.entity_ids

        # Relationships
        rel_refs: set[str] = set()
        for i, rel in enumerate(req.relationships):
            if not entity_known(rel.source):
                err("relationship", i, f"unknown source entity reference '{rel.source}'")
            if not entity_known(rel.target):
                err("relationship", i, f"unknown target entity reference '{rel.target}'")
            for handle in _item_refs(rel):
                if handle in rel_refs:
                    err("relationship", i, f"duplicate relationship ref '{handle}'")
                rel_refs.add(handle)
            check_source_ids("relationship", i, rel.source_ids)

        def rel_known(raw: str) -> bool:
            if str(raw).strip() in rel_refs:
                return True
            uid = _as_uuid(raw)
            return uid is not None and uid in state.edge_ids

        # Notes
        for i, note in enumerate(req.notes):
            if not note.body.strip():
                err("note", i, "body is empty")
            if note.entity is not None and not entity_known(note.entity):
                err("note", i, f"unknown entity reference '{note.entity}'")
            if note.relationship is not None and not rel_known(note.relationship):
                err("note", i, f"unknown relationship reference '{note.relationship}'")

        # Events
        for i, event in enumerate(req.events):
            if not event.title.strip():
                err("event", i, "title is empty")
            for raw in event.entities:
                if not entity_known(raw):
                    err("event", i, f"unknown entity reference '{raw}'")
            if event.ends_at is not None and utc(event.ends_at) < utc(event.occurred_at):  # type: ignore[operator]
                err("event", i, "ends_at is before occurred_at")

        # Clusters (matched by name, case-insensitive; one entry per name per payload)
        cluster_names: set[str] = set()
        for i, cl in enumerate(req.clusters):
            key = cluster_svc.name_key(cl.name)
            if key in cluster_names:
                err("cluster", i, f"duplicate cluster name '{cl.name}'")
            cluster_names.add(key)
            for raw in cl.entities:
                if not entity_known(raw):
                    err("cluster", i, f"unknown entity reference '{raw}'")

        if errors:
            raise BulkValidationError(errors)

    # ------------------------------------------------------------------
    # Phase 2: writes (single transaction, committed by apply())
    # ------------------------------------------------------------------

    async def _write(self, project_id: UUID, req: BulkRequest, state: "_State") -> BulkOutcome:
        merge = req.merge
        created = BulkCreated()
        updated_entities: set[UUID] = set()
        updated_edges: set[UUID] = set()
        refs: dict[str, UUID] = {}
        touched_entities: dict[UUID, Entity] = {}
        touched_edges: dict[UUID, Edge] = {}
        entity_ids_out: list[UUID] = []
        edge_ids_out: list[UUID] = []

        # -- sources --------------------------------------------------
        source_ref_map: dict[str, UUID] = {}
        for src in req.sources:
            source, was_created = await self._upsert_source(project_id, src, merge)
            if was_created:
                created.sources += 1
            for handle in _item_refs(src):
                source_ref_map[handle] = source.id

        def resolve_source(raw: str) -> UUID:
            key = str(raw).strip()
            if key in source_ref_map:
                return source_ref_map[key]
            return _as_uuid(raw)  # type: ignore[return-value]  # validated

        # -- entities -------------------------------------------------
        entity_ref_map: dict[str, UUID] = {}
        new_entity_ids: set[UUID] = set()
        for item in req.entities:
            key = (item.type.value, normalize_value(item.type, item.value))
            entity = state.entities_by_key.get(key)
            if entity is None:
                entity = self._new_entity(project_id, item)
                self.session.add(entity)
                state.entities_by_key[key] = entity
                state.entity_ids.add(entity.id)
                new_entity_ids.add(entity.id)
                created.entities += 1
                apply_links = True
            elif merge == "skip":
                apply_links = False
            else:
                changed = self._merge_entity(entity, item, merge)
                apply_links = True
                if changed and entity.id not in new_entity_ids:
                    updated_entities.add(entity.id)
            if apply_links:
                before = list(entity.source_ids or [])
                for raw in item.source_ids or []:
                    add_source_id(entity, resolve_source(raw))
                if (item.source_url or "").strip():
                    await self.provenance.link_source_url(project_id, entity)
                if entity.source_ids != before and entity.id not in new_entity_ids:
                    updated_entities.add(entity.id)
                self.session.add(entity)
            for handle in _item_refs(item):
                entity_ref_map[handle] = entity.id
                refs[handle] = entity.id
            touched_entities[entity.id] = entity
            if entity.id not in entity_ids_out:
                entity_ids_out.append(entity.id)

        def resolve_entity(raw: str) -> UUID:
            key = str(raw).strip()
            if key in entity_ref_map:
                return entity_ref_map[key]
            return _as_uuid(raw)  # type: ignore[return-value]  # validated

        # Entities must exist before edges/notes reference them (FK checks).
        await self.session.flush()

        # -- relationships ---------------------------------------------
        rel_ref_map: dict[str, UUID] = {}
        new_edge_ids: set[UUID] = set()
        for rel in req.relationships:
            source_id = resolve_entity(rel.source)
            target_id = resolve_entity(rel.target)
            key = (source_id, target_id, normalize_label(rel.label))
            edge = state.edges_by_key.get(key)
            if edge is None:
                edge = self._new_edge(project_id, source_id, target_id, rel)
                self.session.add(edge)
                state.edges_by_key[key] = edge
                state.edge_ids.add(edge.id)
                new_edge_ids.add(edge.id)
                created.relationships += 1
                apply_links = True
            elif merge == "skip":
                apply_links = False
            else:
                changed = self._merge_edge(edge, rel, merge)
                apply_links = True
                if changed and edge.id not in new_edge_ids:
                    updated_edges.add(edge.id)
            if apply_links:
                before = list(edge.source_ids or [])
                for raw in rel.source_ids or []:
                    add_source_id(edge, resolve_source(raw))
                if (rel.source_url or "").strip():
                    await self.provenance.link_source_url(project_id, edge)
                if edge.source_ids != before and edge.id not in new_edge_ids:
                    updated_edges.add(edge.id)
                self.session.add(edge)
            for handle in _item_refs(rel):
                rel_ref_map[handle] = edge.id
            touched_edges[edge.id] = edge
            if edge.id not in edge_ids_out:
                edge_ids_out.append(edge.id)

        await self.session.flush()

        def resolve_rel(raw: str) -> UUID:
            key = str(raw).strip()
            if key in rel_ref_map:
                return rel_ref_map[key]
            return _as_uuid(raw)  # type: ignore[return-value]  # validated

        # -- notes (deduplicated on target + identical body) ----------
        for note_item in req.notes:
            entity_id = resolve_entity(note_item.entity) if note_item.entity is not None else None
            rel_id = resolve_rel(note_item.relationship) if note_item.relationship is not None else None
            body = note_item.body.strip()
            note_key = (entity_id, rel_id, body)
            if note_key in state.note_keys:
                continue
            state.note_keys.add(note_key)
            self.session.add(
                Note(
                    project_id=project_id,
                    body=body,
                    entity_id=entity_id,
                    relationship_id=rel_id,
                    author=note_item.author,
                )
            )
            created.notes += 1

        # -- events (deduplicated on title + occurred_at) -------------
        for ev in req.events:
            entity_ids = [resolve_entity(raw) for raw in ev.entities]
            entity_ids = list(dict.fromkeys(entity_ids))
            ev_key = self._event_key(ev.title, ev.occurred_at)
            existing = state.events_by_key.get(ev_key)
            if existing is None:
                event = InvestigationEvent(
                    project_id=project_id,
                    title=ev.title.strip(),
                    description=ev.description,
                    occurred_at=utc(ev.occurred_at),  # type: ignore[arg-type]
                    ends_at=utc(ev.ends_at),
                    entity_ids=entity_ids,
                    lat=ev.lat,
                    lon=ev.lon,
                    location_label=ev.location_label,
                    source_url=ev.source_url,
                    accessed_at=utc(ev.accessed_at),
                    confidence=ev.confidence,
                    notes=ev.notes,
                )
                self.session.add(event)
                state.events_by_key[ev_key] = event
                created.events += 1
            elif merge != "skip":
                self._merge_event(existing, ev, entity_ids, merge)
                self.session.add(existing)

        # -- clusters (matched by name, members merged) ----------------
        if req.clusters:
            await self.session.flush()
            all_clusters = await cluster_svc.list_clusters(self.session, project_id)
            by_name = {cluster_svc.name_key(c.name): c for c in all_clusters}
            for cl in req.clusters:
                cluster = by_name.get(cluster_svc.name_key(cl.name))
                if cluster is None:
                    cluster = Cluster(
                        project_id=project_id,
                        name=cl.name,
                        color=cl.color or DEFAULT_CLUSTER_COLOR,
                        collapsed=bool(cl.collapsed),
                        notes=cl.notes or "",
                        entity_ids=[],
                    )
                    self.session.add(cluster)
                    all_clusters.append(cluster)
                    by_name[cluster_svc.name_key(cl.name)] = cluster
                elif merge != "skip":
                    self._merge_cluster(cluster, cl, merge)
                    self.session.add(cluster)
                await cluster_svc.add_members(
                    self.session,
                    project_id,
                    cluster,
                    [resolve_entity(raw) for raw in cl.entities],
                    others=all_clusters,
                )

        await self.session.flush()

        response = BulkResponse(
            investigation_id=project_id,
            created=created,
            updated=BulkUpdated(entities=len(updated_entities), relationships=len(updated_edges)),
            refs=refs,
            entity_ids=entity_ids_out,
            relationship_ids=edge_ids_out,
        )
        return BulkOutcome(
            response=response,
            entities=list(touched_entities.values()),
            edges=list(touched_edges.values()),
        )

    # ------------------------------------------------------------------
    # Builders / merge rules
    # ------------------------------------------------------------------

    async def _upsert_source(self, project_id: UUID, src: BulkSource, merge: MergeMode) -> tuple[Source, bool]:
        existing = await self.provenance.find_source(project_id, src.url)
        if existing is None:
            return await self.provenance.upsert_source(
                project_id,
                src.url,
                accessed_at=src.accessed_at,
                title=src.title,
                publisher=src.publisher,
                notes=src.notes,
            )
        if merge == "overwrite":
            for attr in ("title", "publisher", "notes"):
                value = getattr(src, attr)
                if value:
                    setattr(existing, attr, value)
            if src.accessed_at is not None:
                existing.accessed_at = utc(src.accessed_at)
            self.session.add(existing)
        elif merge == "fill":
            for attr in ("title", "publisher", "notes"):
                value = getattr(src, attr)
                if value and not getattr(existing, attr):
                    setattr(existing, attr, value)
            if existing.accessed_at is None and src.accessed_at is not None:
                existing.accessed_at = utc(src.accessed_at)
            self.session.add(existing)
        return existing, False

    @staticmethod
    def _new_entity(project_id: UUID, item: BulkEntity) -> Entity:
        source = (item.source or "agent").strip() or "agent"
        return Entity(
            type=item.type,
            value=collapse_ws(item.value),
            properties=dict(item.properties or {}),
            icon=item.icon or "",
            weight=item.weight if item.weight is not None else 1,
            notes=item.notes or "",
            tags=list(dict.fromkeys(item.tags or [])),
            source=source,
            origin_source=(item.origin_source or source).strip() or source,
            project_id=project_id,
            confidence=item.confidence or DEFAULT_CONFIDENCE,
            source_url=(item.source_url or "").strip(),
            accessed_at=utc(item.accessed_at),
            source_ids=[],
        )

    @staticmethod
    def _merge_entity(entity: Entity, item: BulkEntity, merge: MergeMode) -> bool:
        before = entity.model_dump()
        if merge == "overwrite":
            given = item.model_dump(exclude_unset=True)
            entity.value = collapse_ws(item.value)
            for attr in ("properties", "icon", "weight", "notes", "source", "origin_source"):
                if attr in given and given[attr] is not None:
                    setattr(entity, attr, given[attr])
            if item.tags is not None:
                entity.tags = list(dict.fromkeys(item.tags))
            if item.confidence is not None:
                entity.confidence = item.confidence
            if item.source_url is not None:
                entity.source_url = item.source_url.strip()
            if item.accessed_at is not None:
                entity.accessed_at = utc(item.accessed_at)
        else:  # fill
            props = dict(entity.properties or {})
            for k, v in (item.properties or {}).items():
                props.setdefault(k, v)
            entity.properties = props
            entity.tags = list(dict.fromkeys([*(entity.tags or []), *(item.tags or [])]))
            entity.notes = _append_text(entity.notes, item.notes or "")
            if item.confidence is not None:
                entity.confidence = higher_confidence(entity.confidence, item.confidence)
            if item.source_url and not (entity.source_url or "").strip():
                entity.source_url = item.source_url.strip()
            if item.accessed_at is not None and entity.accessed_at is None:
                entity.accessed_at = utc(item.accessed_at)
            if item.weight is not None:
                entity.weight = max(entity.weight, item.weight)
            if item.icon and not entity.icon:
                entity.icon = item.icon
        changed = entity.model_dump() != before
        if changed:
            entity.updated_at = utcnow()
        return changed

    @staticmethod
    def _new_edge(project_id: UUID, source_id: UUID, target_id: UUID, rel: BulkRelationship) -> Edge:
        return Edge(
            source_id=source_id,
            target_id=target_id,
            label=collapse_ws(rel.label),
            weight=rel.weight if rel.weight is not None else 1,
            properties=dict(rel.properties or {}),
            bidirectional=bool(rel.bidirectional),
            source_transform=rel.source_transform or "",
            notes=rel.notes or "",
            project_id=project_id,
            confidence=rel.confidence or DEFAULT_CONFIDENCE,
            source_url=(rel.source_url or "").strip(),
            accessed_at=utc(rel.accessed_at),
            source_ids=[],
        )

    @staticmethod
    def _merge_edge(edge: Edge, rel: BulkRelationship, merge: MergeMode) -> bool:
        before = edge.model_dump()
        if merge == "overwrite":
            if rel.weight is not None:
                edge.weight = rel.weight
            if rel.properties is not None:
                edge.properties = dict(rel.properties)
            if rel.bidirectional is not None:
                edge.bidirectional = rel.bidirectional
            if rel.source_transform is not None:
                edge.source_transform = rel.source_transform
            if rel.notes is not None:
                edge.notes = rel.notes
            if rel.confidence is not None:
                edge.confidence = rel.confidence
            if rel.source_url is not None:
                edge.source_url = rel.source_url.strip()
            if rel.accessed_at is not None:
                edge.accessed_at = utc(rel.accessed_at)
        else:  # fill
            props = dict(edge.properties or {})
            for k, v in (rel.properties or {}).items():
                props.setdefault(k, v)
            edge.properties = props
            edge.notes = _append_text(edge.notes, rel.notes or "")
            if rel.confidence is not None:
                edge.confidence = higher_confidence(edge.confidence, rel.confidence)
            if rel.source_url and not (edge.source_url or "").strip():
                edge.source_url = rel.source_url.strip()
            if rel.accessed_at is not None and edge.accessed_at is None:
                edge.accessed_at = utc(rel.accessed_at)
            if rel.weight is not None:
                edge.weight = max(edge.weight, rel.weight)
            if rel.bidirectional:
                edge.bidirectional = True
        return edge.model_dump() != before

    @staticmethod
    def _merge_cluster(cluster: Cluster, cl: Any, merge: MergeMode) -> None:
        before = (cluster.color, cluster.collapsed, cluster.notes)
        if merge == "overwrite":
            if cl.color is not None:
                cluster.color = cl.color
            if cl.collapsed is not None:
                cluster.collapsed = cl.collapsed
            if cl.notes is not None:
                cluster.notes = cl.notes
        else:  # fill
            if cl.color is not None and cluster.color == DEFAULT_CLUSTER_COLOR:
                cluster.color = cl.color
            cluster.notes = _append_text(cluster.notes, cl.notes or "")
        if (cluster.color, cluster.collapsed, cluster.notes) != before:
            cluster.updated_at = utcnow()

    @staticmethod
    def _merge_event(event: InvestigationEvent, ev: BulkEvent, entity_ids: list[UUID], merge: MergeMode) -> None:
        if merge == "overwrite":
            given = ev.model_dump(exclude_unset=True)
            for attr in ("description", "lat", "lon", "location_label", "source_url", "notes"):
                if attr in given:
                    setattr(event, attr, given[attr])
            if "ends_at" in given:
                event.ends_at = utc(ev.ends_at)
            if "accessed_at" in given:
                event.accessed_at = utc(ev.accessed_at)
            if "confidence" in given:
                event.confidence = ev.confidence
            if "entities" in given or ev.entities:
                event.entity_ids = entity_ids
        else:
            event.entity_ids = list(dict.fromkeys([*(event.entity_ids or []), *entity_ids]))
            event.confidence = higher_confidence(event.confidence, ev.confidence)
            if not event.description and ev.description:
                event.description = ev.description
            if event.ends_at is None and ev.ends_at is not None:
                event.ends_at = utc(ev.ends_at)
            if event.lat is None and ev.lat is not None:
                event.lat = ev.lat
            if event.lon is None and ev.lon is not None:
                event.lon = ev.lon
            if not event.location_label and ev.location_label:
                event.location_label = ev.location_label
            if not event.source_url and ev.source_url:
                event.source_url = ev.source_url
            if event.accessed_at is None and ev.accessed_at is not None:
                event.accessed_at = utc(ev.accessed_at)
            event.notes = _append_text(event.notes, ev.notes)
        event.updated_at = utcnow()


@dataclass
class _State:
    entity_ids: set[UUID] = field(default_factory=set)
    entities_by_key: dict[tuple[str, str], Entity] = field(default_factory=dict)
    edge_ids: set[UUID] = field(default_factory=set)
    edges_by_key: dict[tuple[UUID, UUID, str], Edge] = field(default_factory=dict)
    source_ids: set[UUID] = field(default_factory=set)
    events_by_key: dict[tuple[str, str], InvestigationEvent] = field(default_factory=dict)
    note_keys: set[tuple[UUID | None, UUID | None, str]] = field(default_factory=set)
