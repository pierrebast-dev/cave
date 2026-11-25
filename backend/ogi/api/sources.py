"""Sources: ``/investigations/{investigation_id}/sources``."""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from ogi.api.dependencies import get_graph_engine
from ogi.api.investigation_deps import DEFAULT_LIMIT, MAX_LIMIT, not_found, require_investigation
from ogi.db.database import get_session
from ogi.models.project import Project
from ogi.models.provenance import utc
from ogi.models.source import Source, SourceCreate, SourceRead, SourceUpdate
from ogi.services.normalize import normalize_url
from ogi.services.provenance import ProvenanceService

router = APIRouter(prefix="/investigations/{investigation_id}/sources", tags=["sources"])


async def _get_source(session: AsyncSession, project: Project, source_id: UUID) -> Source:
    source = await session.get(Source, source_id)
    if source is None or source.project_id != project.id:
        raise not_found("Source")
    return source


def _conflict(existing: Source) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "message": "A source with this normalized URL already exists",
            "existing_id": str(existing.id),
        },
    )


@router.get("", response_model=list[SourceRead], summary="List sources")
async def list_sources(
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    offset: int = Query(0, ge=0),
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> list[SourceRead]:
    """Sources with `linked_entity_ids` / `linked_relationship_ids` computed from `source_ids`."""
    rows = await session.execute(
        select(Source)
        .where(Source.project_id == project.id)
        .order_by(Source.created_at, Source.id)
        .offset(offset)
        .limit(limit)
    )
    service = ProvenanceService(session)
    links = await service.linked_ids(project.id)
    return [await service.to_read(s, links) for s in rows.scalars().all()]


@router.post("", response_model=SourceRead, status_code=201, summary="Register a source",
             responses={409: {"description": "Normalized URL already registered (existing id in details)"}})
async def create_source(
    data: SourceCreate,
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> SourceRead:
    if not normalize_url(data.url):
        raise HTTPException(status_code=400, detail="url must not be empty")
    service = ProvenanceService(session)
    existing = await service.find_source(project.id, data.url)
    if existing is not None:
        raise _conflict(existing)
    source, _ = await service.upsert_source(
        project.id,
        data.url,
        accessed_at=data.accessed_at,
        title=data.title,
        publisher=data.publisher,
        notes=data.notes,
    )
    await session.commit()
    await session.refresh(source)
    return await service.to_read(source)


@router.get("/{source_id}", response_model=SourceRead, summary="Get a source")
async def get_source(
    source_id: UUID,
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> SourceRead:
    source = await _get_source(session, project, source_id)
    return await ProvenanceService(session).to_read(source)


@router.patch("/{source_id}", response_model=SourceRead, summary="Update a source")
async def update_source(
    source_id: UUID,
    data: SourceUpdate,
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> SourceRead:
    source = await _get_source(session, project, source_id)
    service = ProvenanceService(session)
    changes = data.model_dump(exclude_unset=True)
    if "url" in changes:
        url = (changes.pop("url") or "").strip()
        key = normalize_url(url)
        if not key:
            raise HTTPException(status_code=400, detail="url must not be empty")
        other = await service.find_source(project.id, url)
        if other is not None and other.id != source.id:
            raise _conflict(other)
        source.url, source.normalized_url = url, key
    for attr, value in changes.items():
        setattr(source, attr, utc(value) if attr == "accessed_at" else (value if value is not None else ""))
    session.add(source)
    await session.commit()
    await session.refresh(source)
    return await service.to_read(source)


@router.delete("/{source_id}", status_code=204, summary="Delete a source (unlinks it everywhere)")
async def delete_source(
    source_id: UUID,
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> None:
    """Removes the source and its id from every entity/relationship `source_ids` list."""
    source = await _get_source(session, project, source_id)
    await ProvenanceService(session).unlink_source(project.id, source.id)
    await session.delete(source)
    await session.commit()
    # Cached graph objects may still carry the id: strip it in place.
    engine = get_graph_engine(project.id)
    for obj in [*engine.entities.values(), *engine.edges.values()]:
        if source_id in (obj.source_ids or []):
            obj.source_ids = [sid for sid in obj.source_ids if sid != source_id]
