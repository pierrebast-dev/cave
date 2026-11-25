"""Investigation (= project) helpers: counts and read models."""
from __future__ import annotations

from uuid import UUID

from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from ogi.models.edge import Edge
from ogi.models.entity import Entity
from ogi.models.investigation import InvestigationCounts, InvestigationRead
from ogi.models.investigation_event import InvestigationEvent
from ogi.models.note import Note
from ogi.models.project import Project
from ogi.models.source import Source

_COUNTED = (
    ("entities", Entity),
    ("relationships", Edge),
    ("notes", Note),
    ("sources", Source),
    ("events", InvestigationEvent),
)


async def count_by_project(
    session: AsyncSession, project_ids: list[UUID] | None = None
) -> dict[UUID, InvestigationCounts]:
    """Counts of every resource, grouped by project (one GROUP BY query per table)."""
    out: dict[UUID, InvestigationCounts] = {}
    for attr, model in _COUNTED:
        stmt = select(model.project_id, func.count()).group_by(model.project_id)
        if project_ids is not None:
            stmt = stmt.where(model.project_id.in_(project_ids))
        for project_id, count in (await session.execute(stmt)).all():
            setattr(out.setdefault(project_id, InvestigationCounts()), attr, int(count))
    return out


async def investigation_read(session: AsyncSession, project: Project) -> InvestigationRead:
    counts = (await count_by_project(session, [project.id])).get(project.id, InvestigationCounts())
    return to_read(project, counts)


def to_read(project: Project, counts: InvestigationCounts | None = None) -> InvestigationRead:
    return InvestigationRead(
        id=project.id,
        name=project.name,
        description=project.description,
        created_at=project.created_at,
        updated_at=project.updated_at,
        counts=counts or InvestigationCounts(),
    )
