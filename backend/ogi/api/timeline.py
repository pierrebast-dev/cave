from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from ogi.api.dependencies import get_timeline_store, require_project
from ogi.models import TimelineResponse
from ogi.store.timeline_store import TimelineStore
from ogi.models.project import Project

router = APIRouter(prefix="/projects/{project_id}", tags=["timeline"])


@router.get("/timeline", response_model=TimelineResponse)
async def get_timeline(
    project_id: UUID,
    interval: str = Query("day", pattern="^(minute|hour|day|week)$"),
    since: datetime | None = Query(None, description="Include events on/after this ISO timestamp"),
    until: datetime | None = Query(None, description="Include events on/before this ISO timestamp"),
    _project: Project = Depends(require_project),
    store: TimelineStore = Depends(get_timeline_store),
) -> TimelineResponse:
    return await store.get_timeline(project_id, interval=interval, since=since, until=until)
