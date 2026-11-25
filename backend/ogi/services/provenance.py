"""Source records and their links to entities / relationships.

Nothing here commits: callers own the transaction (single-object routes commit
right after, the bulk service commits once at the end).
"""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from ogi.models.edge import Edge
from ogi.models.entity import Entity
from ogi.models.provenance import utc, utcnow
from ogi.models.source import Source, SourceRead
from ogi.services.normalize import normalize_url


def add_source_id(obj: Entity | Edge, source_id: UUID) -> None:
    """Append ``source_id`` to ``obj.source_ids`` (re-assigning so the JSON column is dirtied)."""
    current = list(obj.source_ids or [])
    if source_id not in current:
        obj.source_ids = [*current, source_id]


class ProvenanceService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def find_source(self, project_id: UUID, url: str) -> Source | None:
        key = normalize_url(url)
        if not key:
            return None
        stmt = select(Source).where(Source.project_id == project_id, Source.normalized_url == key)
        return (await self.session.execute(stmt)).scalars().first()

    async def upsert_source(
        self,
        project_id: UUID,
        url: str,
        *,
        accessed_at: datetime | None = None,
        title: str = "",
        publisher: str = "",
        notes: str = "",
    ) -> tuple[Source, bool]:
        """Return the investigation's Source for ``url`` (created if missing) and whether it was created."""
        existing = await self.find_source(project_id, url)
        if existing is not None:
            changed = False
            if title and not existing.title:
                existing.title, changed = title, True
            if publisher and not existing.publisher:
                existing.publisher, changed = publisher, True
            if notes and not existing.notes:
                existing.notes, changed = notes, True
            if existing.accessed_at is None:
                existing.accessed_at, changed = utc(accessed_at) or utcnow(), True
            if changed:
                self.session.add(existing)
            return existing, False
        source = Source(
            project_id=project_id,
            url=url.strip(),
            normalized_url=normalize_url(url),
            title=title,
            publisher=publisher,
            notes=notes,
            accessed_at=utc(accessed_at) or utcnow(),
        )
        self.session.add(source)
        return source, True

    async def link_source_url(self, project_id: UUID, obj: Entity | Edge) -> Source | None:
        """If ``obj.source_url`` is set, upsert its Source and add the id to ``obj.source_ids``."""
        url = (obj.source_url or "").strip()
        if not url or not normalize_url(url):
            return None
        source, _created = await self.upsert_source(project_id, url, accessed_at=obj.accessed_at)
        add_source_id(obj, source.id)
        return source

    async def validate_source_ids(self, project_id: UUID, source_ids: list[UUID]) -> list[UUID]:
        """Return the ids that do not exist in this investigation."""
        if not source_ids:
            return []
        stmt = select(Source.id).where(Source.project_id == project_id, Source.id.in_(source_ids))
        found = set((await self.session.execute(stmt)).scalars().all())
        return [sid for sid in source_ids if sid not in found]

    async def linked_ids(self, project_id: UUID) -> dict[UUID, tuple[list[UUID], list[UUID]]]:
        """source id -> (linked entity ids, linked relationship ids), computed from ``source_ids``."""
        links: dict[UUID, tuple[list[UUID], list[UUID]]] = {}
        entity_rows = await self.session.execute(
            select(Entity.id, Entity.source_ids).where(Entity.project_id == project_id)
        )
        for entity_id, source_ids in entity_rows.all():
            for sid in source_ids or []:
                links.setdefault(sid, ([], []))[0].append(entity_id)
        edge_rows = await self.session.execute(
            select(Edge.id, Edge.source_ids).where(Edge.project_id == project_id)
        )
        for edge_id, source_ids in edge_rows.all():
            for sid in source_ids or []:
                links.setdefault(sid, ([], []))[1].append(edge_id)
        return links

    async def to_read(self, source: Source, links: dict | None = None) -> SourceRead:
        if links is None:
            links = await self.linked_ids(source.project_id)
        entity_ids, edge_ids = links.get(source.id, ([], []))
        return SourceRead(
            **source.model_dump(exclude={"normalized_url"}),
            linked_entity_ids=list(entity_ids),
            linked_relationship_ids=list(edge_ids),
        )

    async def unlink_source(self, project_id: UUID, source_id: UUID) -> None:
        """Remove ``source_id`` from every entity/relationship ``source_ids`` of the investigation."""
        for model in (Entity, Edge):
            rows = (
                await self.session.execute(select(model).where(model.project_id == project_id))
            ).scalars().all()
            for obj in rows:
                if source_id in (obj.source_ids or []):
                    obj.source_ids = [sid for sid in obj.source_ids if sid != source_id]
                    self.session.add(obj)
