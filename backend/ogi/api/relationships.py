"""Agent-facing relationship (edge) routes: ``/investigations/{investigation_id}/relationships``."""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import func, or_, select

from ogi.api.investigation_deps import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    not_found,
    require_investigation,
    sync_graph,
)
from ogi.db.database import get_session
from ogi.models.edge import Edge, EdgeCreate, EdgeUpdate
from ogi.models.entity import Entity
from ogi.models.investigation import BulkRelationship, BulkRequest
from ogi.models.project import Project
from ogi.models.provenance import Confidence
from ogi.services.bulk import BulkService, BulkValidationError
from ogi.services.deletion import delete_edges
from ogi.services.provenance import ProvenanceService
from ogi.store.edge_store import EdgeStore

router = APIRouter(prefix="/investigations/{investigation_id}/relationships", tags=["relationships"])


async def _get_edge(session: AsyncSession, project: Project, edge_id: UUID) -> Edge:
    edge = await session.get(Edge, edge_id)
    if edge is None or edge.project_id != project.id:
        raise not_found("Relationship")
    return edge


async def _check_endpoints(session: AsyncSession, project: Project, *entity_ids: UUID) -> None:
    for entity_id in entity_ids:
        entity = await session.get(Entity, entity_id)
        if entity is None:
            raise HTTPException(status_code=400, detail=f"Entity {entity_id} does not exist")
        if entity.project_id != project.id:
            raise HTTPException(
                status_code=400, detail=f"Entity {entity_id} belongs to another investigation"
            )


@router.get("", response_model=list[Edge], summary="List / filter relationships")
async def list_relationships(
    response: Response,
    entity_id: UUID | None = Query(None, description="Either end of the relationship"),
    label: str | None = Query(None, description="Exact label (case-insensitive)"),
    confidence: Confidence | None = Query(None),
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    offset: int = Query(0, ge=0),
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> list[Edge]:
    """Paginated list ordered by creation time; total in `X-Total-Count`."""
    stmt = select(Edge).where(Edge.project_id == project.id)
    if entity_id is not None:
        stmt = stmt.where(or_(Edge.source_id == entity_id, Edge.target_id == entity_id))
    if label is not None:
        stmt = stmt.where(func.lower(Edge.label) == label.strip().lower())
    if confidence is not None:
        stmt = stmt.where(Edge.confidence == confidence)
    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    response.headers["X-Total-Count"] = str(total)
    rows = await session.execute(stmt.order_by(Edge.created_at, Edge.id).offset(offset).limit(limit))
    return list(rows.scalars().all())


@router.post("", response_model=Edge, status_code=201, summary="Create (or merge) one relationship")
async def create_relationship(
    data: EdgeCreate,
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> Edge:
    """Both ends must belong to the investigation (400 otherwise). An identical
    `(source, target, label)` relationship is completed (`fill`) and returned."""
    await _check_endpoints(session, project, data.source_id, data.target_id)
    item = BulkRelationship(
        source=str(data.source_id),
        target=str(data.target_id),
        label=data.label,
        weight=data.weight,
        properties=data.properties,
        bidirectional=data.bidirectional,
        source_transform=data.source_transform,
        notes=data.notes,
        confidence=data.confidence,
        source_url=data.source_url,
        accessed_at=data.accessed_at,
        source_ids=[str(s) for s in data.source_ids],
    )
    try:
        outcome = await BulkService(session).apply(project.id, BulkRequest(relationships=[item]))
    except BulkValidationError as exc:
        raise HTTPException(status_code=400, detail=exc.as_payload()) from exc
    sync_graph(project.id, edges=outcome.edges)
    return outcome.edges[0]


@router.get("/{relationship_id}", response_model=Edge, summary="Get one relationship")
async def get_relationship(
    relationship_id: UUID,
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> Edge:
    return await _get_edge(session, project, relationship_id)


@router.patch("/{relationship_id}", response_model=Edge, summary="Update a relationship (incl. provenance)")
async def update_relationship(
    relationship_id: UUID,
    data: EdgeUpdate,
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> Edge:
    await _get_edge(session, project, relationship_id)
    if data.source_ids:
        missing = await ProvenanceService(session).validate_source_ids(project.id, data.source_ids)
        if missing:
            raise HTTPException(status_code=400, detail=f"Unknown source ids: {[str(m) for m in missing]}")
    updated = await EdgeStore(session).update(relationship_id, data)
    if updated is None:
        raise not_found("Relationship")
    sync_graph(project.id, edges=[updated])
    return updated


@router.delete("/{relationship_id}", status_code=204, summary="Delete a relationship (and its notes)")
async def delete_relationship(
    relationship_id: UUID,
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> None:
    edge = await _get_edge(session, project, relationship_id)
    await delete_edges(session, project.id, [edge.id])
    sync_graph(project.id, removed_edge_ids=[relationship_id])
