"""Clusters: ``/investigations/{investigation_id}/clusters`` and ``/projects/{project_id}/clusters``.

Both prefixes share the same handlers (the UI uses ``/projects/...``).
docs/STEP4-SPEC.md §1.
"""
from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy.ext.asyncio import AsyncSession

from ogi.api.investigation_deps import not_found, require_investigation
from ogi.db.database import get_session
from ogi.models.cluster import Cluster, ClusterCreate, ClusterMembers, ClusterRead, ClusterUpdate
from ogi.models.project import Project
from ogi.models.provenance import utcnow
from ogi.services import clusters as svc


async def require_project_by_id(
    project_id: UUID = Path(..., description="Project (investigation) id"),
    session: AsyncSession = Depends(get_session),
) -> Project:
    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


def _conflict(existing: Cluster) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "message": "A cluster with this name already exists in the investigation",
            "existing_id": str(existing.id),
        },
    )


async def _check_name(session: AsyncSession, project: Project, name: str, exclude_id: UUID | None = None) -> None:
    existing = await svc.find_by_name(session, project.id, name, exclude_id=exclude_id)
    if existing is not None:
        raise _conflict(existing)


async def _check_entities(session: AsyncSession, project: Project, entity_ids: list[UUID]) -> None:
    foreign = await svc.foreign_entity_ids(session, project.id, entity_ids)
    if foreign:
        raise HTTPException(
            status_code=400,
            detail={
                "message": "entity_ids do not belong to this investigation",
                "entity_ids": [str(i) for i in foreign],
            },
        )


async def _get_cluster(session: AsyncSession, project: Project, cluster_id: UUID) -> Cluster:
    cluster = await session.get(Cluster, cluster_id)
    if cluster is None or cluster.project_id != project.id:
        raise not_found("Cluster")
    return cluster


async def _commit(session: AsyncSession, cluster: Cluster) -> Cluster:
    await session.commit()
    await session.refresh(cluster)
    return cluster


ProjectDep = Callable[..., Coroutine[Any, Any, Project]]


def build_router(prefix: str, project_dep: ProjectDep, *, include_in_schema: bool = True) -> APIRouter:
    router = APIRouter(prefix=prefix, tags=["clusters"], include_in_schema=include_in_schema)

    @router.get("", response_model=list[ClusterRead], summary="List clusters")
    async def list_clusters(
        project: Project = Depends(project_dep),
        session: AsyncSession = Depends(get_session),
    ) -> list[Cluster]:
        """Clusters of the investigation, oldest first."""
        return await svc.list_clusters(session, project.id)

    @router.post(
        "",
        response_model=ClusterRead,
        status_code=201,
        summary="Create a cluster",
        responses={409: {"description": "Name already used (case-insensitive)"}, 400: {"description": "Foreign entity id"}},
    )
    async def create_cluster(
        data: ClusterCreate,
        project: Project = Depends(project_dep),
        session: AsyncSession = Depends(get_session),
    ) -> Cluster:
        """Named, coloured group. `entity_ids` are moved out of any other cluster."""
        await _check_name(session, project, data.name)
        await _check_entities(session, project, data.entity_ids)
        cluster = Cluster(
            project_id=project.id,
            name=data.name,
            color=data.color,
            collapsed=data.collapsed,
            notes=data.notes,
            entity_ids=[],
        )
        session.add(cluster)
        await session.flush()
        await svc.add_members(session, project.id, cluster, data.entity_ids)
        return await _commit(session, cluster)

    @router.get("/{cluster_id}", response_model=ClusterRead, summary="Get a cluster")
    async def get_cluster(
        cluster_id: UUID,
        project: Project = Depends(project_dep),
        session: AsyncSession = Depends(get_session),
    ) -> Cluster:
        return await _get_cluster(session, project, cluster_id)

    @router.patch("/{cluster_id}", response_model=ClusterRead, summary="Update a cluster")
    async def update_cluster(
        cluster_id: UUID,
        data: ClusterUpdate,
        project: Project = Depends(project_dep),
        session: AsyncSession = Depends(get_session),
    ) -> Cluster:
        """Any of `name, color, collapsed, notes, entity_ids` (`entity_ids` replaces the list)."""
        cluster = await _get_cluster(session, project, cluster_id)
        changes = data.model_dump(exclude_unset=True)
        for key in ("name", "color", "collapsed", "notes"):
            if key in changes and changes[key] is None:
                raise HTTPException(status_code=400, detail=f"{key} must not be null")
        if "name" in changes:
            await _check_name(session, project, changes["name"], exclude_id=cluster.id)
        entity_ids = changes.pop("entity_ids", None)
        if entity_ids is not None:
            await _check_entities(session, project, entity_ids)
        for key, value in changes.items():
            setattr(cluster, key, value)
        if entity_ids is not None:
            await svc.replace_members(session, project.id, cluster, entity_ids)
        cluster.updated_at = utcnow()
        session.add(cluster)
        return await _commit(session, cluster)

    @router.delete("/{cluster_id}", status_code=204, summary="Delete a cluster (entities are kept)")
    async def delete_cluster(
        cluster_id: UUID,
        project: Project = Depends(project_dep),
        session: AsyncSession = Depends(get_session),
    ) -> None:
        cluster = await _get_cluster(session, project, cluster_id)
        await session.delete(cluster)
        await session.commit()

    @router.post("/{cluster_id}/members", response_model=ClusterRead, summary="Add members")
    async def add_members(
        cluster_id: UUID,
        data: ClusterMembers,
        project: Project = Depends(project_dep),
        session: AsyncSession = Depends(get_session),
    ) -> Cluster:
        """Append entities, moving them out of any other cluster of the investigation."""
        cluster = await _get_cluster(session, project, cluster_id)
        await _check_entities(session, project, data.entity_ids)
        await svc.add_members(session, project.id, cluster, data.entity_ids)
        return await _commit(session, cluster)

    @router.delete("/{cluster_id}/members", response_model=ClusterRead, summary="Remove members")
    async def remove_members(
        cluster_id: UUID,
        data: ClusterMembers,
        project: Project = Depends(project_dep),
        session: AsyncSession = Depends(get_session),
    ) -> Cluster:
        """Remove entities from the cluster; unknown ids are ignored."""
        cluster = await _get_cluster(session, project, cluster_id)
        svc.remove_members(cluster, data.entity_ids)
        session.add(cluster)
        return await _commit(session, cluster)

    return router


router = build_router("/investigations/{investigation_id}/clusters", require_investigation)
projects_router = build_router("/projects/{project_id}/clusters", require_project_by_id)
