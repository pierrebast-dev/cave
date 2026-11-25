"""Shared dependencies/helpers for the agent-facing ``/investigations`` API.

An *investigation* is the agent-facing name of a project, a *relationship* the
agent-facing name of an edge. Paths expose ``{investigation_id}``.
"""
from __future__ import annotations

from collections.abc import Iterable
from uuid import UUID

from fastapi import Depends, HTTPException, Path
from sqlalchemy.ext.asyncio import AsyncSession

from ogi.api.dependencies import get_graph_engine
from ogi.db.database import get_session
from ogi.models.edge import Edge
from ogi.models.entity import Entity
from ogi.models.project import Project

DEFAULT_LIMIT = 500
MAX_LIMIT = 5000

INVESTIGATION_ID_DOC = "Investigation (project) id"


async def require_investigation(
    investigation_id: UUID = Path(..., description=INVESTIGATION_ID_DOC),
    session: AsyncSession = Depends(get_session),
) -> Project:
    """Resolve ``{investigation_id}`` or answer 404."""
    project = await session.get(Project, investigation_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Investigation not found")
    return project


def not_found(kind: str) -> HTTPException:
    return HTTPException(status_code=404, detail=f"{kind} not found")


def sync_graph(
    project_id: UUID,
    *,
    entities: Iterable[Entity] = (),
    edges: Iterable[Edge] = (),
    removed_entity_ids: Iterable[UUID] = (),
    removed_edge_ids: Iterable[UUID] = (),
) -> None:
    """Keep the per-project in-memory graph cache consistent with DB writes."""
    engine = get_graph_engine(project_id)
    for entity_id in removed_entity_ids:
        engine.remove_entity(entity_id)
    for edge_id in removed_edge_ids:
        engine.remove_edge(edge_id)
    for entity in entities:
        engine.add_entity(entity)
    for edge in edges:
        engine.remove_edge(edge.id)
        try:
            engine.add_edge(edge)
        except ValueError:
            pass  # endpoints not loaded yet: the next GET /graph hydration adds it
