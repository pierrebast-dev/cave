"""Explicit cascades for deletes.

The database also cascades (FKs ``ON DELETE CASCADE``; SQLite runs with
``PRAGMA foreign_keys=ON``), but doing it explicitly keeps behaviour identical
on any backend and also cleans JSON id lists the database cannot see
(event ``entity_ids``, entity/edge ``source_ids``, cluster ``entity_ids``).
"""
from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import or_, select

from ogi.models.edge import Edge
from ogi.models.entity import Entity
from ogi.models.investigation_event import InvestigationEvent
from ogi.models.note import Note
from ogi.services.clusters import unlink_entities


async def delete_edges(session: AsyncSession, project_id: UUID, edge_ids: list[UUID], *, commit: bool = True) -> None:
    ids = set(edge_ids)
    if not ids:
        return
    notes = (
        await session.execute(select(Note).where(Note.project_id == project_id, Note.relationship_id.in_(ids)))
    ).scalars().all()
    for note in notes:
        await session.delete(note)
    for edge_id in ids:
        edge = await session.get(Edge, edge_id)
        if edge is not None:
            await session.delete(edge)
    if commit:
        await session.commit()


async def delete_entities(session: AsyncSession, project_id: UUID, entity_ids: list[UUID]) -> list[UUID]:
    """Delete entities with their relationships and notes; unlink them from events.

    Returns the ids of the relationships removed by the cascade.
    """
    ids = set(entity_ids)
    if not ids:
        return []
    edges = (
        await session.execute(
            select(Edge.id).where(
                Edge.project_id == project_id,
                or_(Edge.source_id.in_(ids), Edge.target_id.in_(ids)),
            )
        )
    ).scalars().all()
    edge_ids = list(edges)
    await delete_edges(session, project_id, edge_ids, commit=False)

    notes = (
        await session.execute(select(Note).where(Note.project_id == project_id, Note.entity_id.in_(ids)))
    ).scalars().all()
    for note in notes:
        await session.delete(note)

    events = (
        await session.execute(select(InvestigationEvent).where(InvestigationEvent.project_id == project_id))
    ).scalars().all()
    for event in events:
        if any(eid in ids for eid in event.entity_ids or []):
            event.entity_ids = [eid for eid in event.entity_ids if eid not in ids]
            session.add(event)
    await unlink_entities(session, project_id, ids)
    await session.flush()

    for entity_id in ids:
        entity = await session.get(Entity, entity_id)
        if entity is not None:
            await session.delete(entity)
    await session.commit()
    return edge_ids
