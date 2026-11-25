"""Agent-facing entity routes: ``/investigations/{investigation_id}/entities``."""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import func, select

from ogi.api.investigation_deps import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    not_found,
    require_investigation,
    sync_graph,
)
from ogi.db.database import get_session
from ogi.models.entity import Entity, EntityCreate, EntityType, EntityUpdate
from ogi.models.investigation import BULK_EXAMPLE, BulkEntity, BulkRequest, BulkResponse
from ogi.models.project import Project
from ogi.models.provenance import Confidence
from ogi.services.bulk import BulkService, BulkValidationError
from ogi.services.deletion import delete_entities
from ogi.services.provenance import ProvenanceService
from ogi.store.entity_store import EntityStore

router = APIRouter(prefix="/investigations/{investigation_id}/entities", tags=["entities"])

_BULK_ERROR_EXAMPLE = {
    "error": {
        "code": "BULK_VALIDATION_ERROR",
        "message": "Bulk payload rejected; nothing was written",
        "details": [
            {"kind": "relationship", "index": 0, "message": "unknown target entity reference 'x9'"}
        ],
    }
}


async def _get_entity(session: AsyncSession, project: Project, entity_id: UUID) -> Entity:
    entity = await session.get(Entity, entity_id)
    if entity is None or entity.project_id != project.id:
        raise not_found("Entity")
    return entity


# NOTE: /bulk is declared before /{entity_id} routes on purpose.
@router.post(
    "/bulk",
    response_model=BulkResponse,
    summary="Bulk upsert entities, relationships, notes, sources and events",
    tags=["agent"],
    responses={
        422: {
            "description": "Validation failed (BULK_VALIDATION_ERROR); nothing written",
            "content": {"application/json": {"example": _BULK_ERROR_EXAMPLE}},
        }
    },
)
async def bulk_upsert(
    payload: BulkRequest = Body(..., openapi_examples={"spec": {"summary": "Person + org", "value": BULK_EXAMPLE}}),
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> BulkResponse:
    """Atomic upsert (API spec §4).

    * `ref` (or an exported `id`) is a client-side handle; `source`/`target`/`entity`/
      `relationship`/`entities[]` accept a ref from this payload **or** an existing UUID.
    * Entities dedupe on `(type, normalized value)`; relationships on
      `(source, target, label casefold)`.
    * `merge`: `fill` (default) completes existing items and keeps the higher confidence,
      `overwrite` replaces given fields, `skip` leaves existing items untouched.
    * Limits: 5000 entities and 10000 relationships per call.
    * Any error -> 422 `BULK_VALIDATION_ERROR` with `details[{kind,index,message}]`; nothing written.

    An `ogi-agent/v1` export document is accepted as-is.
    """
    outcome = await BulkService(session).apply(project.id, payload)
    sync_graph(project.id, entities=outcome.entities, edges=outcome.edges)
    return outcome.response


@router.get("", response_model=list[Entity], summary="List / filter entities")
async def list_entities(
    response: Response,
    type: EntityType | None = Query(None, description="Entity type"),
    confidence: Confidence | None = Query(None),
    q: str | None = Query(None, description="Case-insensitive substring of value"),
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    offset: int = Query(0, ge=0),
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> list[Entity]:
    """Paginated list ordered by creation time. The total match count is in `X-Total-Count`."""
    stmt = select(Entity).where(Entity.project_id == project.id)
    if type is not None:
        stmt = stmt.where(Entity.type == type)
    if confidence is not None:
        stmt = stmt.where(Entity.confidence == confidence)
    if q:
        stmt = stmt.where(Entity.value.ilike(f"%{q.strip()}%"))
    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    response.headers["X-Total-Count"] = str(total)
    rows = await session.execute(stmt.order_by(Entity.created_at, Entity.id).offset(offset).limit(limit))
    return list(rows.scalars().all())


@router.post("", response_model=Entity, status_code=201, summary="Create (or merge) one entity")
async def create_entity(
    data: EntityCreate,
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> Entity:
    """Creates the entity; if one with the same type and normalized value exists it is
    completed (`fill` merge) and returned. A non-empty `source_url` upserts a Source."""
    item = BulkEntity(
        ref="e",
        type=data.type,
        value=data.value,
        properties=data.properties,
        weight=data.weight,
        notes=data.notes,
        tags=data.tags,
        source=data.source,
        origin_source=data.origin_source,
        confidence=data.confidence,
        source_url=data.source_url,
        accessed_at=data.accessed_at,
        source_ids=[str(s) for s in data.source_ids],
    )
    try:
        outcome = await BulkService(session).apply(project.id, BulkRequest(entities=[item]))
    except BulkValidationError as exc:
        raise HTTPException(status_code=400, detail=exc.as_payload()) from exc
    sync_graph(project.id, entities=outcome.entities)
    return outcome.entities[0]


@router.get("/{entity_id}", response_model=Entity, summary="Get one entity")
async def get_entity(
    entity_id: UUID,
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> Entity:
    return await _get_entity(session, project, entity_id)


@router.patch("/{entity_id}", response_model=Entity, summary="Update an entity (any field incl. provenance)")
async def update_entity(
    entity_id: UUID,
    data: EntityUpdate,
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> Entity:
    await _get_entity(session, project, entity_id)
    if data.source_ids:
        missing = await ProvenanceService(session).validate_source_ids(project.id, data.source_ids)
        if missing:
            raise HTTPException(status_code=400, detail=f"Unknown source ids: {[str(m) for m in missing]}")
    updated = await EntityStore(session).update(entity_id, data)
    if updated is None:
        raise not_found("Entity")
    sync_graph(project.id, entities=[updated])
    return updated


@router.delete("/{entity_id}", status_code=204, summary="Delete an entity (cascades relationships and notes)")
async def delete_entity(
    entity_id: UUID,
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> None:
    entity = await _get_entity(session, project, entity_id)
    await delete_entities(session, project.id, [entity.id])
    sync_graph(project.id, removed_entity_ids=[entity.id])

