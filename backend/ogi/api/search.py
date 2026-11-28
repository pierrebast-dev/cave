"""Global full-text search (docs/STEP6-SPEC.md §2).

* ``GET /investigations/{investigation_id}/search?q=`` — one investigation
  (also mounted under ``/projects/{project_id}/search`` for the UI).
* ``GET /search?q=`` — every investigation (hits carry ``project_name``).
"""
from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import SQLModel

from ogi.api.clusters import require_project_by_id
from ogi.api.investigation_deps import require_investigation
from ogi.db.database import get_session
from ogi.models.project import Project
from ogi.store.search_store import DEFAULT_SEARCH_LIMIT, MAX_SEARCH_LIMIT, SEARCH_KINDS, SearchHit, SearchStore

ProjectDep = Callable[..., Coroutine[Any, Any, Project]]


class SearchHitRead(SQLModel):
    kind: Literal["entity", "note", "source", "cluster"]
    id: UUID
    project_id: UUID
    project_name: str | None = None
    title: str
    snippet: str
    highlights: list[list[int]] = []
    entity_id: UUID | None = None
    entity_type: str | None = None
    relationship_id: UUID | None = None
    score: float = 0.0


class SearchResponse(SQLModel):
    query: str
    hits: list[SearchHitRead]
    engine: Literal["fts5", "like"]


def _kinds(raw: str | None) -> list[str] | None:
    if not raw:
        return None
    return [k.strip() for k in raw.split(",") if k.strip() in SEARCH_KINDS] or None


def _read(hit: SearchHit) -> SearchHitRead:
    return SearchHitRead(
        kind=hit.kind,  # type: ignore[arg-type]
        id=hit.id,
        project_id=hit.project_id,
        project_name=hit.project_name,
        title=hit.title,
        snippet=hit.snippet,
        highlights=[[a, b] for a, b in hit.highlights],
        entity_id=hit.entity_id,
        entity_type=hit.entity_type,
        relationship_id=hit.relationship_id,
        score=hit.score,
    )


async def _run(session: AsyncSession, q: str, project_id: UUID | None, kinds: str | None, limit: int) -> SearchResponse:
    store = SearchStore(session)
    hits = await store.search(q, project_id=project_id, kinds=_kinds(kinds), limit=limit)
    engine = "fts5" if await store._has_fts() else "like"
    return SearchResponse(query=q, hits=[_read(h) for h in hits], engine=engine)  # type: ignore[arg-type]


_Q = Query(..., min_length=1, max_length=200, description="Words; every word must match (prefix match)")
_KINDS = Query(None, description="Comma list of entity,note,source,cluster (default all)")
_LIMIT = Query(DEFAULT_SEARCH_LIMIT, ge=1, le=MAX_SEARCH_LIMIT)


def build_router(prefix: str, project_dep: ProjectDep, *, include_in_schema: bool = True) -> APIRouter:
    router = APIRouter(prefix=prefix, tags=["search"], include_in_schema=include_in_schema)

    @router.get("/search", response_model=SearchResponse, summary="Full-text search in one investigation")
    async def search_investigation(
        q: str = _Q,
        kinds: str | None = _KINDS,
        limit: int = _LIMIT,
        project: Project = Depends(project_dep),
        session: AsyncSession = Depends(get_session),
    ) -> SearchResponse:
        """Entities (value, property values, tags, notes field), notes, sources and clusters.
        SQLite: FTS5 (accent-insensitive, prefix match, bm25 ranking with title x10).
        PostgreSQL: ILIKE on the same fields. `highlights` = `[start, end)` ranges in `snippet`."""
        return await _run(session, q, project.id, kinds, limit)

    return router


router = build_router("/investigations/{investigation_id}", require_investigation)
projects_router = build_router("/projects/{project_id}", require_project_by_id, include_in_schema=False)
global_router = APIRouter(tags=["search"])


@global_router.get("/search", response_model=SearchResponse, summary="Full-text search across investigations")
async def search_all(
    q: str = _Q,
    kinds: str | None = _KINDS,
    limit: int = _LIMIT,
    session: AsyncSession = Depends(get_session),
) -> SearchResponse:
    return await _run(session, q, None, kinds, limit)
