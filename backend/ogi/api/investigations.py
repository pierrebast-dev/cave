"""Investigations: CRUD, summary and canonical graph export (agent-facing projects)."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from ogi.api.dependencies import _graph_engines
from ogi.api.investigation_deps import require_investigation
from ogi.db.database import get_session
from ogi.local_user import LOCAL_USER_ID
from ogi.models.investigation import (
    ExportDocument,
    InvestigationCreate,
    InvestigationRead,
    InvestigationSummary,
    InvestigationUpdate,
)
from ogi.models.project import Project
from ogi.models.provenance import utcnow
from ogi.services.export_doc import build_export_document
from ogi.services.investigations import count_by_project, investigation_read, to_read
from ogi.services.summary import build_summary

router = APIRouter(prefix="/investigations", tags=["investigations"])


@router.post(
    "",
    response_model=InvestigationRead,
    status_code=201,
    summary="Create an investigation",
)
async def create_investigation(
    data: InvestigationCreate,
    session: AsyncSession = Depends(get_session),
) -> InvestigationRead:
    """Create a new investigation (stored as a project, visible in the UI)."""
    project = Project(name=data.name, description=data.description, owner_id=LOCAL_USER_ID)
    session.add(project)
    await session.commit()
    await session.refresh(project)
    return to_read(project)


@router.get("", response_model=list[InvestigationRead], summary="List investigations")
async def list_investigations(session: AsyncSession = Depends(get_session)) -> list[InvestigationRead]:
    """All investigations, most recently updated first, with resource counts."""
    projects = (await session.execute(select(Project).order_by(Project.updated_at.desc()))).scalars().all()
    counts = await count_by_project(session)
    return [to_read(p, counts.get(p.id)) for p in projects]


@router.get("/{investigation_id}", response_model=InvestigationRead, summary="Get an investigation")
async def get_investigation(
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> InvestigationRead:
    return await investigation_read(session, project)


@router.patch("/{investigation_id}", response_model=InvestigationRead, summary="Rename / describe an investigation")
async def update_investigation(
    data: InvestigationUpdate,
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> InvestigationRead:
    changes = data.model_dump(exclude_unset=True, exclude_none=True)
    for key, value in changes.items():
        setattr(project, key, value)
    if changes:
        project.updated_at = utcnow()
        session.add(project)
        await session.commit()
        await session.refresh(project)
    return await investigation_read(session, project)


@router.delete("/{investigation_id}", status_code=204, summary="Delete an investigation and everything in it")
async def delete_investigation(
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> None:
    project_id = project.id
    await session.delete(project)
    await session.commit()
    _graph_engines.pop(project_id, None)


@router.get(
    "/{investigation_id}/summary",
    response_model=InvestigationSummary,
    summary="Investigation summary (JSON or markdown digest)",
    responses={200: {"content": {"text/markdown": {"schema": {"type": "string"}}}}},
    tags=["agent"],
)
async def get_summary(
    format: Literal["json", "markdown"] = Query(
        "json", description="`markdown` returns only the digest as text/markdown"
    ),
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
):
    """Counts, type breakdown, confidence histograms, hubs (top 10 by degree), connected
    components, entities to verify, unsourced count, timeline span, recent entities and a
    markdown `digest` (<= 4000 chars) suitable for an LLM context window."""
    summary = await build_summary(session, project)
    if format == "markdown":
        return PlainTextResponse(summary.digest, media_type="text/markdown; charset=utf-8")
    return summary


@router.get(
    "/{investigation_id}/graph/export",
    response_model=ExportDocument,
    summary="Export the investigation as an ogi-agent/v1 document",
    tags=["agent"],
)
async def export_graph(
    project: Project = Depends(require_investigation),
    session: AsyncSession = Depends(get_session),
) -> ExportDocument:
    """Canonical document. It can be POSTed unchanged to `/investigations/{id}/entities/bulk`
    (ids act as refs) or to the legacy JSON import endpoint."""
    return await build_export_document(session, project)
