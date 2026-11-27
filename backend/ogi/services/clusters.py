"""Cluster membership rules (docs/STEP4-SPEC.md §1).

* An entity belongs to at most one cluster of its investigation: adding it to a
  cluster removes it from every other cluster (same transaction).
* Deleting an entity removes its id from every cluster (``unlink_entities``).

None of these helpers commits: callers own the transaction.
"""
from __future__ import annotations

from collections.abc import Iterable
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from ogi.models.cluster import Cluster
from ogi.models.entity import Entity
from ogi.models.provenance import utcnow


def name_key(name: str) -> str:
    return " ".join((name or "").split()).casefold()


def dedupe(ids: Iterable[UUID]) -> list[UUID]:
    return list(dict.fromkeys(ids))


async def list_clusters(session: AsyncSession, project_id: UUID) -> list[Cluster]:
    rows = await session.execute(
        select(Cluster).where(Cluster.project_id == project_id).order_by(Cluster.created_at, Cluster.id)
    )
    return list(rows.scalars().all())


async def find_by_name(
    session: AsyncSession, project_id: UUID, name: str, *, exclude_id: UUID | None = None
) -> Cluster | None:
    key = name_key(name)
    for cluster in await list_clusters(session, project_id):
        if cluster.id != exclude_id and name_key(cluster.name) == key:
            return cluster
    return None


async def foreign_entity_ids(session: AsyncSession, project_id: UUID, entity_ids: Iterable[UUID]) -> list[UUID]:
    """Ids that are not entities of ``project_id`` (order kept, deduplicated)."""
    ids = dedupe(entity_ids)
    if not ids:
        return []
    known = set(
        (
            await session.execute(
                select(Entity.id).where(Entity.project_id == project_id, Entity.id.in_(ids))
            )
        ).scalars().all()
    )
    return [i for i in ids if i not in known]


def _strip(cluster: Cluster, ids: set[UUID]) -> bool:
    current = list(cluster.entity_ids or [])
    kept = [i for i in current if i not in ids]
    if kept != current:
        cluster.entity_ids = kept
        cluster.updated_at = utcnow()
        return True
    return False


async def _detach_from_others(
    session: AsyncSession, project_id: UUID, cluster: Cluster, ids: set[UUID], others: list[Cluster] | None = None
) -> None:
    for other in others if others is not None else await list_clusters(session, project_id):
        if other.id != cluster.id and _strip(other, ids):
            session.add(other)


async def add_members(
    session: AsyncSession,
    project_id: UUID,
    cluster: Cluster,
    entity_ids: Iterable[UUID],
    *,
    others: list[Cluster] | None = None,
) -> None:
    """Append ``entity_ids`` (validated) to ``cluster``, moving them out of other clusters."""
    ids = dedupe(entity_ids)
    if not ids:
        return
    await _detach_from_others(session, project_id, cluster, set(ids), others)
    current = list(cluster.entity_ids or [])
    merged = dedupe([*current, *ids])
    if merged != current:
        cluster.entity_ids = merged
        cluster.updated_at = utcnow()
    session.add(cluster)


async def replace_members(session: AsyncSession, project_id: UUID, cluster: Cluster, entity_ids: Iterable[UUID]) -> None:
    ids = dedupe(entity_ids)
    await _detach_from_others(session, project_id, cluster, set(ids))
    cluster.entity_ids = ids
    cluster.updated_at = utcnow()
    session.add(cluster)


def remove_members(cluster: Cluster, entity_ids: Iterable[UUID]) -> None:
    _strip(cluster, set(entity_ids))


async def unlink_entities(session: AsyncSession, project_id: UUID, entity_ids: Iterable[UUID]) -> None:
    """Remove deleted entity ids from every cluster of the investigation (no commit)."""
    ids = set(entity_ids)
    if not ids:
        return
    for cluster in await list_clusters(session, project_id):
        if _strip(cluster, ids):
            session.add(cluster)
