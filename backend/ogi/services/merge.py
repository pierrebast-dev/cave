"""Explicit merge of duplicate entities (docs/STEP6-SPEC.md §1.4).

``merge_entities(keep, [dup...])`` folds every duplicate into ``keep`` in one
transaction, then deletes the duplicates:

* **fields**: properties are completed (``keep`` wins on conflicts; a different
  duplicate value is kept under ``aliases``), tags unioned, notes appended,
  confidence = the higher one, ``source_ids`` unioned, empty ``source_url`` filled.
* **relationships**: re-pointed to ``keep``. An edge that would become a self-loop is
  deleted; an edge that would duplicate an existing one (same endpoints + label,
  case-insensitive) is deleted after moving its notes/sources onto the survivor.
* **notes** attached to a duplicate move to ``keep``.
* **events**: duplicate ids replaced by ``keep`` in ``entity_ids``.
* **clusters**: ``keep`` inherits the duplicate's cluster when it has none; the
  duplicate ids are removed everywhere.
* **dismissed pairs** that mention a duplicate are removed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import or_, select

from ogi.engine.resolution import fold
from ogi.models.cluster import Cluster
from ogi.models.edge import Edge
from ogi.models.entity import Entity
from ogi.models.investigation_event import InvestigationEvent
from ogi.models.note import Note
from ogi.models.provenance import higher_confidence, utcnow
from ogi.models.resolution import ResolutionDismissal
from ogi.services.normalize import normalize_label


class MergeError(ValueError):
    pass


@dataclass
class MergeOutcome:
    entity: Entity
    merged_ids: list[UUID]
    moved_edges: list[Edge] = field(default_factory=list)
    removed_edge_ids: list[UUID] = field(default_factory=list)
    notes_moved: int = 0


def _merge_fields(keep: Entity, dup: Entity) -> None:
    props = dict(keep.properties or {})
    aliases = list(props.get("aliases") or []) if isinstance(props.get("aliases"), list) else []
    for key, value in (dup.properties or {}).items():
        if key == "aliases" and isinstance(value, list):
            aliases.extend(str(v) for v in value)
        elif key not in props or props[key] in (None, "", [], {}):
            props[key] = value
    if fold(dup.value) != fold(keep.value):
        aliases.append(dup.value)
    seen = {fold(keep.value)}
    unique_aliases = []
    for alias in aliases:
        k = fold(alias)
        if k and k not in seen:
            seen.add(k)
            unique_aliases.append(alias)
    if unique_aliases:
        props["aliases"] = unique_aliases
    keep.properties = props
    keep.tags = list(dict.fromkeys([*(keep.tags or []), *(dup.tags or [])]))
    if dup.notes and dup.notes.strip() and dup.notes.strip() not in (keep.notes or ""):
        keep.notes = f"{keep.notes.rstrip()}\n\n{dup.notes.strip()}".strip()
    keep.confidence = higher_confidence(keep.confidence, dup.confidence)
    keep.source_ids = list(dict.fromkeys([*(keep.source_ids or []), *(dup.source_ids or [])]))
    if not (keep.source_url or "").strip() and (dup.source_url or "").strip():
        keep.source_url = dup.source_url
        keep.accessed_at = keep.accessed_at or dup.accessed_at
    keep.weight = max(keep.weight or 1, dup.weight or 1)


async def merge_entities(
    session: AsyncSession, project_id: UUID, keep_id: UUID, merge_ids: list[UUID]
) -> MergeOutcome:
    ids = [i for i in dict.fromkeys(merge_ids) if i != keep_id]
    if not ids:
        raise MergeError("merge_ids must contain at least one entity other than keep_id")
    keep = await session.get(Entity, keep_id)
    if keep is None or keep.project_id != project_id:
        raise MergeError("keep_id is not an entity of this investigation")
    dups: list[Entity] = []
    for i in ids:
        dup = await session.get(Entity, i)
        if dup is None or dup.project_id != project_id:
            raise MergeError(f"{i} is not an entity of this investigation")
        dups.append(dup)
    dup_ids = set(ids)

    for dup in dups:
        _merge_fields(keep, dup)
    keep.updated_at = utcnow()
    session.add(keep)

    # Relationships: re-point, drop self-loops and duplicates.
    edges = list(
        (
            await session.execute(
                select(Edge).where(
                    Edge.project_id == project_id,
                    or_(Edge.source_id.in_(dup_ids | {keep_id}), Edge.target_id.in_(dup_ids | {keep_id})),
                )
            )
        ).scalars().all()
    )
    outcome = MergeOutcome(entity=keep, merged_ids=ids)
    survivors: dict[tuple[UUID, UUID, str], Edge] = {}
    # Edges already on `keep` win over moved ones.
    ordered = sorted(edges, key=lambda e: 0 if (e.source_id not in dup_ids and e.target_id not in dup_ids) else 1)
    for edge in ordered:
        src = keep_id if edge.source_id in dup_ids else edge.source_id
        tgt = keep_id if edge.target_id in dup_ids else edge.target_id
        touched = src != edge.source_id or tgt != edge.target_id
        key = (src, tgt, normalize_label(edge.label))
        if src == tgt:
            outcome.removed_edge_ids.append(edge.id)
            continue
        survivor = survivors.get(key)
        if survivor is not None:
            survivor.source_ids = list(dict.fromkeys([*(survivor.source_ids or []), *(edge.source_ids or [])]))
            survivor.confidence = higher_confidence(survivor.confidence, edge.confidence)
            session.add(survivor)
            outcome.removed_edge_ids.append(edge.id)
            for note in (await session.execute(select(Note).where(Note.relationship_id == edge.id))).scalars():
                note.relationship_id = survivor.id
                session.add(note)
            continue
        survivors[key] = edge
        if touched:
            edge.source_id, edge.target_id = src, tgt
            session.add(edge)
            outcome.moved_edges.append(edge)

    # Notes attached to a duplicate move to keep.
    notes = (
        await session.execute(select(Note).where(Note.project_id == project_id, Note.entity_id.in_(dup_ids)))
    ).scalars().all()
    for note in notes:
        note.entity_id = keep_id
        note.updated_at = utcnow()
        session.add(note)
    outcome.notes_moved = len(notes)
    await session.flush()

    # Notes of removed relationships were moved to a survivor above; self-loop notes go.
    for edge_id in outcome.removed_edge_ids:
        for note in (await session.execute(select(Note).where(Note.relationship_id == edge_id))).scalars():
            await session.delete(note)
        edge = await session.get(Edge, edge_id)
        if edge is not None:
            await session.delete(edge)

    events = (
        await session.execute(select(InvestigationEvent).where(InvestigationEvent.project_id == project_id))
    ).scalars().all()
    for event in events:
        if any(eid in dup_ids for eid in event.entity_ids or []):
            event.entity_ids = list(dict.fromkeys(keep_id if eid in dup_ids else eid for eid in event.entity_ids))
            session.add(event)

    clusters = (await session.execute(select(Cluster).where(Cluster.project_id == project_id))).scalars().all()
    keep_in_cluster = any(keep_id in (c.entity_ids or []) for c in clusters)
    for cluster in clusters:
        current = list(cluster.entity_ids or [])
        if not any(i in dup_ids for i in current):
            continue
        if not keep_in_cluster:
            current = [keep_id if i in dup_ids else i for i in current]
            keep_in_cluster = True
        cluster.entity_ids = list(dict.fromkeys(i for i in current if i not in dup_ids))
        cluster.updated_at = utcnow()
        session.add(cluster)

    dismissals = (
        await session.execute(select(ResolutionDismissal).where(ResolutionDismissal.project_id == project_id))
    ).scalars().all()
    for dismissal in dismissals:
        if any(str(i) in dismissal.pair_key for i in dup_ids):
            await session.delete(dismissal)

    await session.flush()
    for dup in dups:
        await session.delete(dup)
    await session.commit()
    await session.refresh(keep)
    for edge in outcome.moved_edges:
        await session.refresh(edge)
    return outcome
