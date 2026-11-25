"""Investigation events: ``/investigations/{investigation_id}/events``.

These dated facts also appear in the derived feed ``GET /projects/{id}/events``
(event_type ``investigation_event``) used by the timeline and map UI.
"""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from ogi.api.investigation_deps import DEFAULT_LIMIT, MAX_LIMIT, not_found, require_investigation
from ogi.db.database import get_session
from ogi.models.entity import Entity
from ogi.models.investigation_event import (
    InvestigationEvent,
    InvestigationEventCreate,
    InvestigationEventRead,
    InvestigationEventUpdate,
)
from ogi.models.project import Project
from ogi.models.provenance import utc, utcnow

router = APIRouter(prefix="/investigations/{investigation_id}/events", tags=["events"])


async def _check_entities(session: AsyncSession, project: Project, entity_ids: list[UUID]) -> list[UUID]:
    unique = list(dict.fromkeys(entity_ids))
    if not unique:
        return []
    rows = await session.execute(
        select(Entity.id).where(Entity.project_id == project.id, Entity.id.in_(unique))
    )
    found = set(rows.scalars().all())
    missing = [str(eid) for eid in unique if eid not in found]
    if missing:
        raise HTTPException(status_code=400, detail=f"Unknown entity ids for this investigation: {missing}")
    return unique


async def _get_event(session: AsyncSession, project: Project, event_id: UUID) -> InvestigationEvent:
    event = await session.get(InvestigationEvent, event_id)
    if event is None or event.project_id != project.id:
        raise not_found("Event")
    return event


@router.get("", response_model=list[InvestigationEventRead], summary="List events (chronological)")
async def list_events(
    since: datetime | None = Query(None, description="occurred_at >= since"),
    until: datetime | None = Query(None, description="occurred_at <= until"),
    entity_id: UUID | None = Query(None, description="Only events involving this entity"),
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    offset: int = Query(0, ge=0),
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> list[InvestigationEvent]:
    stmt = select(InvestigationEvent).where(InvestigationEvent.project_id == project.id)
    if since is not None:
        stmt = stmt.where(InvestigationEvent.occurred_at >= utc(since))
    if until is not None:
        stmt = stmt.where(InvestigationEvent.occurred_at <= utc(until))
    rows = list(
        (await session.execute(stmt.order_by(InvestigationEvent.occurred_at, InvestigationEvent.id)))
        .scalars()
        .all()
    )
    if entity_id is not None:  # JSON list column: filter in Python (portable across backends)
        rows = [r for r in rows if entity_id in (r.entity_ids or [])]
    return rows[offset : offset + limit]


@router.post("", response_model=InvestigationEventRead, status_code=201, summary="Record an event")
async def create_event(
    data: InvestigationEventCreate,
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> InvestigationEvent:
    """`occurred_at` accepts a date (`2019-03-01`) or a datetime; naive values are UTC."""
    entity_ids = await _check_entities(session, project, data.entity_ids)
    if data.ends_at is not None and utc(data.ends_at) < utc(data.occurred_at):  # type: ignore[operator]
        raise HTTPException(status_code=400, detail="ends_at is before occurred_at")
    payload = data.model_dump()
    payload.update(
        entity_ids=entity_ids,
        occurred_at=utc(data.occurred_at),
        ends_at=utc(data.ends_at),
        accessed_at=utc(data.accessed_at),
    )
    event = InvestigationEvent(project_id=project.id, **payload)
    session.add(event)
    await session.commit()
    await session.refresh(event)
    return event


@router.get("/{event_id}", response_model=InvestigationEventRead, summary="Get an event")
async def get_event(
    event_id: UUID,
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> InvestigationEvent:
    return await _get_event(session, project, event_id)


@router.patch("/{event_id}", response_model=InvestigationEventRead, summary="Update an event")
async def update_event(
    event_id: UUID,
    data: InvestigationEventUpdate,
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> InvestigationEvent:
    event = await _get_event(session, project, event_id)
    changes = data.model_dump(exclude_unset=True)
    if "entity_ids" in changes:
        changes["entity_ids"] = await _check_entities(session, project, changes["entity_ids"] or [])
    for key in ("occurred_at", "ends_at", "accessed_at"):
        if key in changes:
            changes[key] = utc(changes[key])
    if "occurred_at" in changes and changes["occurred_at"] is None:
        raise HTTPException(status_code=400, detail="occurred_at cannot be null")
    if "confidence" in changes and changes["confidence"] is None:
        changes.pop("confidence")
    for key, value in changes.items():
        setattr(event, key, value)
    if event.ends_at is not None and utc(event.ends_at) < utc(event.occurred_at):  # type: ignore[operator]
        raise HTTPException(status_code=400, detail="ends_at is before occurred_at")
    event.updated_at = utcnow()
    session.add(event)
    await session.commit()
    await session.refresh(event)
    return event


@router.delete("/{event_id}", status_code=204, summary="Delete an event")
async def delete_event(
    event_id: UUID,
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> None:
    event = await _get_event(session, project, event_id)
    await session.delete(event)
    await session.commit()
