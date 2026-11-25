"""Notes: ``/investigations/{investigation_id}/notes``."""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from ogi.api.investigation_deps import DEFAULT_LIMIT, MAX_LIMIT, not_found, require_investigation
from ogi.db.database import get_session
from ogi.models.edge import Edge
from ogi.models.entity import Entity
from ogi.models.note import Note, NoteCreate, NoteRead, NoteUpdate
from ogi.models.project import Project
from ogi.models.provenance import utcnow

router = APIRouter(prefix="/investigations/{investigation_id}/notes", tags=["notes"])


async def _check_targets(
    session: AsyncSession, project: Project, entity_id: UUID | None, relationship_id: UUID | None
) -> None:
    if entity_id is not None:
        entity = await session.get(Entity, entity_id)
        if entity is None or entity.project_id != project.id:
            raise HTTPException(status_code=400, detail="entity_id does not belong to this investigation")
    if relationship_id is not None:
        edge = await session.get(Edge, relationship_id)
        if edge is None or edge.project_id != project.id:
            raise HTTPException(status_code=400, detail="relationship_id does not belong to this investigation")


async def _get_note(session: AsyncSession, project: Project, note_id: UUID) -> Note:
    note = await session.get(Note, note_id)
    if note is None or note.project_id != project.id:
        raise not_found("Note")
    return note


@router.get("", response_model=list[NoteRead], summary="List notes")
async def list_notes(
    entity_id: UUID | None = Query(None),
    relationship_id: UUID | None = Query(None),
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    offset: int = Query(0, ge=0),
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> list[Note]:
    """Notes of the investigation, oldest first. Filter by attached entity or relationship."""
    stmt = select(Note).where(Note.project_id == project.id)
    if entity_id is not None:
        stmt = stmt.where(Note.entity_id == entity_id)
    if relationship_id is not None:
        stmt = stmt.where(Note.relationship_id == relationship_id)
    rows = await session.execute(stmt.order_by(Note.created_at, Note.id).offset(offset).limit(limit))
    return list(rows.scalars().all())


@router.post("", response_model=NoteRead, status_code=201, summary="Add a note")
async def create_note(
    data: NoteCreate,
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> Note:
    """Markdown note. Without `entity_id`/`relationship_id` it is an investigation-level note."""
    await _check_targets(session, project, data.entity_id, data.relationship_id)
    note = Note(project_id=project.id, **data.model_dump())
    session.add(note)
    await session.commit()
    await session.refresh(note)
    return note


@router.get("/{note_id}", response_model=NoteRead, summary="Get a note")
async def get_note(
    note_id: UUID,
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> Note:
    return await _get_note(session, project, note_id)


@router.patch("/{note_id}", response_model=NoteRead, summary="Update a note")
async def update_note(
    note_id: UUID,
    data: NoteUpdate,
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> Note:
    note = await _get_note(session, project, note_id)
    changes = data.model_dump(exclude_unset=True)
    if "body" in changes and not (changes["body"] or "").strip():
        raise HTTPException(status_code=400, detail="body must not be empty")
    await _check_targets(session, project, changes.get("entity_id"), changes.get("relationship_id"))
    for key, value in changes.items():
        setattr(note, key, value)
    note.updated_at = utcnow()
    session.add(note)
    await session.commit()
    await session.refresh(note)
    return note


@router.delete("/{note_id}", status_code=204, summary="Delete a note")
async def delete_note(
    note_id: UUID,
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> None:
    note = await _get_note(session, project, note_id)
    await session.delete(note)
    await session.commit()
