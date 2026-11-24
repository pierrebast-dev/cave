from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ogi.api.dependencies import (
    get_entity_store,
    get_entity_registry,
    get_transform_engine,
    get_transform_run_store,
    get_transform_settings_store,
    require_project,
)
from ogi.engine.job_runner import get_job_runner
from ogi.engine.transform_engine import _api_key_services
from ogi.engine.transform_execution_service import (
    TransformExecutionService,
    reject_managed_api_key_settings,
    resolve_transform_settings,
    sanitize_transform_settings,
)
from ogi.local_user import LOCAL_USER_ID
from ogi.models import (
    ENTITY_TYPE_DOCS,
    ENTITY_TYPE_META,
    EntityType,
    EntityTypeDocumentation,
    EntityTypeTransformRef,
    TransformDocumentation,
    TransformInfo,
    TransformRun,
    TransformStatus,
)
from ogi.models.project import Project
from ogi.store.entity_store import EntityStore
from ogi.store.transform_run_store import TransformRunStore
from ogi.store.transform_settings_store import TransformSettingsStore
from ogi.transforms.base import TransformConfig

router = APIRouter(prefix="/transforms", tags=["transforms"])


class RunTransformRequest(BaseModel):
    entity_id: UUID
    project_id: UUID
    config: TransformConfig = Field(default_factory=TransformConfig)


class SaveTransformSettingsRequest(BaseModel):
    settings: dict[str, str] = Field(default_factory=dict)


class TransformSettingsResponse(BaseModel):
    transform_name: str
    settings_schema: list[dict[str, object]]
    defaults: dict[str, str]
    global_settings: dict[str, str]
    user_settings: dict[str, str]
    resolved: dict[str, str]
    can_manage_global: bool


@router.get("/{name}/documentation", response_model=TransformDocumentation)
async def get_transform_documentation(
    name: str,
) -> TransformDocumentation:
    """Long-form docs for one built-in transform."""
    transform = get_transform_engine().get_transform(name)
    if transform is None:
        raise HTTPException(status_code=404, detail=f"Transform '{name}' not found")

    doc = TransformDocumentation(
        name=transform.name,
        display_name=transform.display_name,
        description=transform.description,
        long_description=getattr(transform, "long_description", "") or "",
        when_to_use=getattr(transform, "when_to_use", "") or "",
        limitations=getattr(transform, "limitations", "") or "",
        example_use_cases=list(getattr(transform, "example_use_cases", []) or []),
        input_types=transform.input_types,
        output_types=transform.output_types,
        category=transform.category,
        api_key_services=_api_key_services(transform),
        setting_names=[s.display_name or s.name for s in transform.effective_settings()],
    )

    return doc


@router.get("", response_model=list[TransformInfo])
async def list_transforms() -> list[TransformInfo]:
    return get_transform_engine().list_transforms()


@router.get("/{name}/settings", response_model=TransformSettingsResponse)
async def get_transform_settings(
    name: str,
    store: TransformSettingsStore = Depends(get_transform_settings_store),
) -> TransformSettingsResponse:
    transform = get_transform_engine().get_transform(name)
    if transform is None:
        raise HTTPException(status_code=404, detail=f"Transform '{name}' not found")
    defaults, global_settings, user_settings, resolved = await resolve_transform_settings(
        transform, name, LOCAL_USER_ID, store
    )
    return TransformSettingsResponse(
        transform_name=name,
        settings_schema=[s.model_dump(mode="json") for s in transform.effective_settings()],
        defaults=defaults,
        global_settings=global_settings,
        user_settings=user_settings,
        resolved=resolved,
        can_manage_global=True,
    )


@router.put("/{name}/settings/user", response_model=TransformSettingsResponse)
async def save_user_transform_settings(
    name: str,
    data: SaveTransformSettingsRequest,
    store: TransformSettingsStore = Depends(get_transform_settings_store),
) -> TransformSettingsResponse:
    transform = get_transform_engine().get_transform(name)
    if transform is None:
        raise HTTPException(status_code=404, detail=f"Transform '{name}' not found")
    sanitized = sanitize_transform_settings(transform, data.settings)
    reject_managed_api_key_settings(transform, sanitized)
    await store.set_user(LOCAL_USER_ID, name, sanitized)
    defaults, global_settings, user_settings, resolved = await resolve_transform_settings(
        transform, name, LOCAL_USER_ID, store
    )
    return TransformSettingsResponse(
        transform_name=name,
        settings_schema=[s.model_dump(mode="json") for s in transform.effective_settings()],
        defaults=defaults,
        global_settings=global_settings,
        user_settings=user_settings,
        resolved=resolved,
        can_manage_global=True,
    )


@router.put("/{name}/settings/global", response_model=TransformSettingsResponse)
async def save_global_transform_settings(
    name: str,
    data: SaveTransformSettingsRequest,
    store: TransformSettingsStore = Depends(get_transform_settings_store),
) -> TransformSettingsResponse:
    transform = get_transform_engine().get_transform(name)
    if transform is None:
        raise HTTPException(status_code=404, detail=f"Transform '{name}' not found")
    sanitized = sanitize_transform_settings(transform, data.settings)
    reject_managed_api_key_settings(transform, sanitized)
    await store.set_global(name, sanitized)
    defaults, global_settings, user_settings, resolved = await resolve_transform_settings(
        transform, name, LOCAL_USER_ID, store
    )
    return TransformSettingsResponse(
        transform_name=name,
        settings_schema=[s.model_dump(mode="json") for s in transform.effective_settings()],
        defaults=defaults,
        global_settings=global_settings,
        user_settings=user_settings,
        resolved=resolved,
        can_manage_global=True,
    )


@router.get("/entity-types")
async def list_entity_types(
) -> list[dict[str, str]]:
    registry = get_entity_registry()
    return registry.list_types_dict()


@router.get("/entity-types/{entity_type}/documentation", response_model=EntityTypeDocumentation)
async def get_entity_type_documentation(
    entity_type: EntityType,
) -> EntityTypeDocumentation:
    """Explain an entity type and list the transforms wired to it.

    ``consumed_by`` is what you can run on one; ``produced_by`` is how one gets
    discovered in the first place.
    """
    meta = ENTITY_TYPE_META.get(entity_type, {})
    docs = ENTITY_TYPE_DOCS.get(entity_type, {})

    engine = get_transform_engine()

    def _ref(transform: TransformInfo) -> EntityTypeTransformRef:
        return EntityTypeTransformRef(
            name=transform.name,
            display_name=transform.display_name,
            description=transform.description,
            category=transform.category,
            api_key_services=transform.api_key_services,
        )

    consumed_by: list[EntityTypeTransformRef] = []
    produced_by: list[EntityTypeTransformRef] = []
    for transform in engine.list_transforms():
        if entity_type in transform.input_types:
            consumed_by.append(_ref(transform))
        if entity_type in transform.output_types:
            produced_by.append(_ref(transform))

    sort_key = lambda ref: ref.display_name.lower()  # noqa: E731
    return EntityTypeDocumentation(
        type=entity_type,
        category=str(meta.get("category", "")),
        icon=str(meta.get("icon", "")),
        color=str(meta.get("color", "")),
        description=str(docs.get("description", "")),
        usage=str(docs.get("usage", "")),
        consumed_by=sorted(consumed_by, key=sort_key),
        produced_by=sorted(produced_by, key=sort_key),
    )


@router.get("/for-entity/{entity_id}", response_model=list[TransformInfo])
async def list_transforms_for_entity(
    entity_id: UUID,
    entity_store: EntityStore = Depends(get_entity_store),
) -> list[TransformInfo]:
    entity = await entity_store.get(entity_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    return get_transform_engine().list_for_entity(entity)


@router.post("/{name}/run", response_model=TransformRun)
async def run_transform(
    name: str,
    request: RunTransformRequest,
    entity_store: EntityStore = Depends(get_entity_store),
) -> TransformRun:
    """Validate and schedule a transform; returns the PENDING run immediately.

    Execution happens in the in-process job runner. Progress is pushed over the
    project WebSocket (job_started / job_completed / job_failed) and the run can
    be polled via GET /transforms/runs/{run_id}.
    """
    service = TransformExecutionService()
    prepared = await service.validate_and_prepare(
        transform_name=name,
        entity_id=request.entity_id,
        project_id=request.project_id,
        user_id=LOCAL_USER_ID,
        config_overrides=request.config.settings,
        session=entity_store.session,
    )
    return await service.execute_enqueued(prepared=prepared, session=entity_store.session)


async def cancel_run(run_id: UUID, run_store: TransformRunStore) -> TransformRun:
    """Cancel a PENDING/RUNNING run (shared by the HTTP and WebSocket handlers)."""
    run = await run_store.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Transform run not found")
    if run.status not in (TransformStatus.PENDING, TransformStatus.RUNNING):
        raise HTTPException(status_code=400, detail=f"Cannot cancel a {run.status.value} job")

    # When a live task exists the job runner persists CANCELLED and publishes
    # job_cancelled itself (cancel() waits for that to happen).
    if not await get_job_runner().cancel(run_id):
        # No live task (e.g. orphaned after a restart): finalise it here.
        run.status = TransformStatus.CANCELLED
        run.completed_at = datetime.now(timezone.utc)
        run = await run_store.save(run)
        TransformExecutionService().publish_job_event("job_cancelled", run=run)
        return run
    await run_store.session.refresh(run)
    return run


@router.post("/runs/{run_id}/cancel")
async def cancel_transform(
    run_id: UUID,
    run_store: TransformRunStore = Depends(get_transform_run_store),
) -> dict[str, str]:
    """Cancel a pending/running transform job."""
    await cancel_run(run_id, run_store)
    return {"status": "cancelled", "run_id": str(run_id)}


@router.get("/runs/{run_id}", response_model=TransformRun)
async def get_run(
    run_id: UUID,
    run_store: TransformRunStore = Depends(get_transform_run_store),
) -> TransformRun:
    run = await run_store.get(run_id)
    if run is None:
        run = get_transform_engine().get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Transform run not found")
    return run


@router.get("/project/{project_id}/runs", response_model=list[TransformRun])
async def list_project_runs(
    project_id: UUID,
    _project: Project = Depends(require_project),
    run_store: TransformRunStore = Depends(get_transform_run_store),
) -> list[TransformRun]:
    return await run_store.list_by_project(project_id)
