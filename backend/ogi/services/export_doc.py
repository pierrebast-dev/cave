"""Canonical ``ogi-agent/v1`` export document (API spec §3).

The document is also a valid bulk payload: entity/relationship/source ``id``
values act as refs when re-imported into another investigation.
"""
from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from ogi.models.cluster import ClusterRead
from ogi.models.edge import Edge
from ogi.models.entity import Entity
from ogi.models.investigation import AGENT_DOC_FORMAT, ExportDocument, InvestigationRef
from ogi.models.investigation_event import InvestigationEvent, InvestigationEventRead
from ogi.models.note import Note, NoteRead
from ogi.models.project import Project
from ogi.models.provenance import utcnow
from ogi.models.source import Source
from ogi.services.clusters import list_clusters
from ogi.services.provenance import ProvenanceService


async def build_export_document(session: AsyncSession, project: Project) -> ExportDocument:
    pid: UUID = project.id
    entities = (
        await session.execute(select(Entity).where(Entity.project_id == pid).order_by(Entity.created_at))
    ).scalars().all()
    edges = (
        await session.execute(select(Edge).where(Edge.project_id == pid).order_by(Edge.created_at))
    ).scalars().all()
    notes = (
        await session.execute(select(Note).where(Note.project_id == pid).order_by(Note.created_at))
    ).scalars().all()
    sources = (
        await session.execute(select(Source).where(Source.project_id == pid).order_by(Source.created_at))
    ).scalars().all()
    events = (
        await session.execute(
            select(InvestigationEvent)
            .where(InvestigationEvent.project_id == pid)
            .order_by(InvestigationEvent.occurred_at)
        )
    ).scalars().all()
    clusters = await list_clusters(session, pid)

    provenance = ProvenanceService(session)
    links = await provenance.linked_ids(pid)
    return ExportDocument(
        format=AGENT_DOC_FORMAT,
        exported_at=utcnow(),
        investigation=InvestigationRef(id=pid, name=project.name, description=project.description),
        entities=list(entities),
        relationships=list(edges),
        notes=[NoteRead.model_validate(n, from_attributes=True) for n in notes],
        sources=[await provenance.to_read(s, links) for s in sources],
        events=[InvestigationEventRead.model_validate(e, from_attributes=True) for e in events],
        clusters=[ClusterRead.model_validate(c, from_attributes=True) for c in clusters],
    )
