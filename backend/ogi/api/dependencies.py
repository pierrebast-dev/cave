"""Shared singletons for API route handlers."""
from __future__ import annotations

from uuid import UUID

from fastapi import Depends, HTTPException, Path
from sqlalchemy.ext.asyncio import AsyncSession

from ogi.db.database import get_session
from ogi.engine.entity_registry import EntityRegistry
from ogi.engine.graph_engine import GraphEngine
from ogi.engine.transform_engine import TransformEngine
from ogi.models.project import Project
from ogi.store.project_store import ProjectStore
from ogi.store.entity_store import EntityStore
from ogi.store.edge_store import EdgeStore
from ogi.store.transform_run_store import TransformRunStore
from ogi.store.api_key_store import ApiKeyStore
from ogi.store.transform_settings_store import TransformSettingsStore
from ogi.store.audit_log_store import AuditLogStore
from ogi.store.project_event_store import ProjectEventStore
from ogi.store.timeline_store import TimelineStore
from ogi.store.map_store import MapStore
from ogi.store.location_search_store import LocationSearchStore
from ogi.agent.settings_store import AgentSettingsStore
from ogi.agent.store import AgentRunStore, AgentStepStore
from ogi.agent.project_memory_store import AgentProjectMemoryStore

_transform_engine: TransformEngine | None = None
_entity_registry: EntityRegistry | None = None
_graph_engines: dict[UUID, GraphEngine] = {}

def init_transform_engine(engine: TransformEngine) -> None:
    global _transform_engine
    _transform_engine = engine


def init_entity_registry(registry: EntityRegistry) -> None:
    global _entity_registry
    _entity_registry = registry


async def get_project_store(session: AsyncSession = Depends(get_session)) -> ProjectStore:
    return ProjectStore(session)


async def get_entity_store(session: AsyncSession = Depends(get_session)) -> EntityStore:
    return EntityStore(session)


async def get_edge_store(session: AsyncSession = Depends(get_session)) -> EdgeStore:
    return EdgeStore(session)


def _require_initialized(value: object | None, name: str) -> object:
    if value is None:
        raise RuntimeError(f"{name} has not been initialized")
    return value


def get_transform_engine() -> TransformEngine:
    return _require_initialized(_transform_engine, "Transform engine")  # type: ignore[return-value]


def get_entity_registry() -> EntityRegistry:
    return _require_initialized(_entity_registry, "Entity registry")  # type: ignore[return-value]


async def get_transform_run_store(session: AsyncSession = Depends(get_session)) -> TransformRunStore:
    return TransformRunStore(session)


async def get_api_key_store(session: AsyncSession = Depends(get_session)) -> ApiKeyStore:
    return ApiKeyStore(session)


async def get_transform_settings_store(
    session: AsyncSession = Depends(get_session),
) -> TransformSettingsStore:
    return TransformSettingsStore(session)


async def get_audit_log_store(
    session: AsyncSession = Depends(get_session),
) -> AuditLogStore:
    return AuditLogStore(session)


async def get_project_event_store(
    session: AsyncSession = Depends(get_session),
) -> ProjectEventStore:
    return ProjectEventStore(session)


async def get_timeline_store(
    session: AsyncSession = Depends(get_session),
) -> TimelineStore:
    return TimelineStore(session)


async def get_map_store(
    session: AsyncSession = Depends(get_session),
) -> MapStore:
    return MapStore(session)


async def get_location_search_store(
    session: AsyncSession = Depends(get_session),
) -> LocationSearchStore:
    return LocationSearchStore(session)


async def get_agent_run_store(
    session: AsyncSession = Depends(get_session),
) -> AgentRunStore:
    return AgentRunStore(session)


async def get_agent_step_store(
    session: AsyncSession = Depends(get_session),
) -> AgentStepStore:
    return AgentStepStore(session)


async def get_agent_settings_store(
    session: AsyncSession = Depends(get_session),
) -> AgentSettingsStore:
    return AgentSettingsStore(session)


async def get_agent_project_memory_store(
    session: AsyncSession = Depends(get_session),
) -> AgentProjectMemoryStore:
    return AgentProjectMemoryStore(session)


def get_graph_engine(project_id: UUID) -> GraphEngine:
    if project_id not in _graph_engines:
        _graph_engines[project_id] = GraphEngine()
    return _graph_engines[project_id]


async def require_project(
    project_id: UUID = Path(...),
    store: ProjectStore = Depends(get_project_store),
) -> Project:
    """Resolve the ``{project_id}`` path parameter or answer 404.

    Single-user mode: there are no roles, only an existence check.
    """
    project = await store.get(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project
