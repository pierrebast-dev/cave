"""Entity resolution: ``/investigations/{investigation_id}/resolution`` (+ ``/projects/{project_id}/...``).

docs/STEP6-SPEC.md §1. Both prefixes share the handlers (the UI uses ``/projects``).
"""
from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from ogi.api.clusters import require_project_by_id
from ogi.api.investigation_deps import require_investigation, sync_graph
from ogi.db.database import get_session
from ogi.engine.resolution import DEFAULT_MIN_SCORE, STRONG_THRESHOLD, find_matches, pair_key
from ogi.models.edge import Edge
from ogi.models.entity import Entity, EntityType
from ogi.models.project import Project
from ogi.models.resolution import (
    DismissRequest,
    MatchEntity,
    MatchList,
    MatchRead,
    MatchReason,
    MergeRequest,
    MergeResponse,
    ResolutionDismissal,
)
from ogi.services.merge import MergeError, merge_entities

ProjectDep = Callable[..., Coroutine[Any, Any, Project]]


async def _dismissed(session: AsyncSession, project: Project) -> list[ResolutionDismissal]:
    rows = await session.execute(select(ResolutionDismissal).where(ResolutionDismissal.project_id == project.id))
    return list(rows.scalars().all())


def build_router(prefix: str, project_dep: ProjectDep, *, include_in_schema: bool = True) -> APIRouter:
    router = APIRouter(prefix=prefix, tags=["resolution"], include_in_schema=include_in_schema)

    @router.get("/matches", response_model=MatchList, summary="Find matches (duplicates and strong links)")
    async def list_matches(
        min_score: float = Query(DEFAULT_MIN_SCORE, ge=0, le=1, description="Drop pairs scoring below this"),
        kind: str | None = Query(None, pattern="^(duplicate|link)$"),
        include_dismissed: bool = Query(False),
        limit: int = Query(200, ge=1, le=2000),
        project: Project = Depends(project_dep),
        session: AsyncSession = Depends(get_session),
    ) -> MatchList:
        """Scored entity pairs, best first. `score = 1 - Π(1 - weight)` over the pair's reasons;
        `strong` when `score >= 0.8`. `kind = duplicate` when both entities have the same type and
        share an identity reason (same value / email / phone / name+city / name)."""
        entities = list(
            (await session.execute(select(Entity).where(Entity.project_id == project.id))).scalars().all()
        )
        edges = list((await session.execute(select(Edge).where(Edge.project_id == project.id))).scalars().all())
        dismissed = await _dismissed(session, project)
        matches = find_matches(
            entities,
            edges,
            min_score=min_score,
            dismissed=() if include_dismissed else [d.pair_key for d in dismissed],
        )
        if kind:
            matches = [m for m in matches if m.kind == kind]
        by_id = {e.id: e for e in entities}

        def entity_ref(eid):  # type: ignore[no-untyped-def]
            e = by_id[eid]
            etype = e.type.value if isinstance(e.type, EntityType) else str(e.type)
            return MatchEntity(id=e.id, type=etype, value=e.value)

        return MatchList(
            matches=[
                MatchRead(
                    pair_key=m.pair_key,
                    entity_ids=list(m.entity_ids),
                    entities=[entity_ref(i) for i in m.entity_ids],
                    score=m.score,
                    strong=m.strong,
                    kind=m.kind,  # type: ignore[arg-type]
                    connected=m.connected,
                    reasons=[MatchReason(code=r.code, label=r.label, detail=r.detail, weight=r.weight) for r in m.reasons],
                )
                for m in matches[:limit]
            ],
            total=len(matches),
            entity_count=len(entities),
            strong_threshold=STRONG_THRESHOLD,
            dismissed_count=len(dismissed),
        )

    @router.post("/dismissals", status_code=204, summary="Ignore a candidate pair")
    async def dismiss(
        data: DismissRequest,
        project: Project = Depends(project_dep),
        session: AsyncSession = Depends(get_session),
    ) -> None:
        """Hide the pair from later `GET /matches` (idempotent)."""
        a, b = data.entity_ids
        if a == b:
            raise HTTPException(status_code=400, detail="entity_ids must be two different entities")
        found = (
            await session.execute(select(Entity.id).where(Entity.project_id == project.id, Entity.id.in_([a, b])))
        ).scalars().all()
        if len(set(found)) != 2:
            raise HTTPException(status_code=400, detail="entity_ids do not belong to this investigation")
        key = pair_key(a, b)
        if not any(d.pair_key == key for d in await _dismissed(session, project)):
            session.add(ResolutionDismissal(project_id=project.id, pair_key=key))
            await session.commit()

    @router.delete("/dismissals", status_code=204, summary="Forget every ignored pair")
    async def clear_dismissals(
        project: Project = Depends(project_dep),
        session: AsyncSession = Depends(get_session),
    ) -> None:
        for d in await _dismissed(session, project):
            await session.delete(d)
        await session.commit()

    @router.post(
        "/merge",
        response_model=MergeResponse,
        summary="Merge duplicates into one entity",
        responses={400: {"description": "Unknown / foreign entity ids"}},
    )
    async def merge(
        data: MergeRequest,
        project: Project = Depends(project_dep),
        session: AsyncSession = Depends(get_session),
    ) -> MergeResponse:
        """Keeps `keep_id`; every entity of `merge_ids` is folded into it (properties completed,
        tags/sources unioned, higher confidence kept, value kept as `aliases`), its relationships,
        notes, event links and cluster membership move to `keep_id`, then it is deleted.
        Relationships that become self-loops or duplicates are removed. Not undoable."""
        try:
            outcome = await merge_entities(session, project.id, data.keep_id, data.merge_ids)
        except MergeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        sync_graph(
            project.id,
            entities=[outcome.entity],
            edges=outcome.moved_edges,
            removed_entity_ids=outcome.merged_ids,
            removed_edge_ids=outcome.removed_edge_ids,
        )
        return MergeResponse(
            entity=outcome.entity,
            merged_ids=outcome.merged_ids,
            relationships_moved=len(outcome.moved_edges),
            relationships_removed=outcome.removed_edge_ids,
            notes_moved=outcome.notes_moved,
        )

    return router


router = build_router("/investigations/{investigation_id}/resolution", require_investigation)
projects_router = build_router("/projects/{project_id}/resolution", require_project_by_id, include_in_schema=False)
