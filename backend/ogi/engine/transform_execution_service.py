from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ogi.api.dependencies import get_transform_engine
from ogi.config import settings
from ogi.events import publish as publish_event
from ogi.models import AuditLogCreate, Entity, TransformJobMessage, TransformRun, TransformStatus
from ogi.models.edge import EdgeCreate
from ogi.models.provenance import Confidence
from ogi.store.api_key_store import ApiKeyStore
from ogi.store.audit_log_store import AuditLogStore
from ogi.store.edge_store import EdgeStore
from ogi.store.entity_store import EntityStore
from ogi.store.transform_run_store import TransformRunStore
from ogi.store.transform_settings_store import TransformSettingsStore
from ogi.transforms.base import TransformConfig, TransformSetting

logger = logging.getLogger(__name__)


@dataclass
class PreparedTransform:
    transform_name: str
    project_id: UUID
    user_id: UUID
    entity: Entity
    transform: object
    config_payload: TransformConfig
    injected_services: list[str]


def managed_api_key_names(transform: object) -> set[str]:
    return {
        s.name
        for s in getattr(transform, "settings", [])
        if isinstance(s, TransformSetting) and s.name.endswith("_api_key")
    }


def strip_managed_api_key_settings(transform: object, values: dict[str, str]) -> dict[str, str]:
    blocked = managed_api_key_names(transform)
    return {key: value for key, value in values.items() if key not in blocked}


def reject_managed_api_key_settings(transform: object, values: dict[str, str]) -> None:
    blocked = managed_api_key_names(transform)
    attempted = sorted(key for key in values if key in blocked)
    if attempted:
        raise HTTPException(
            status_code=400,
            detail=(
                f"API key settings must be configured in API Keys, not transform settings: "
                f"{', '.join(attempted)}"
            ),
        )


def _base_default_settings(transform: object) -> dict[str, str]:
    return {
        s.name: s.default
        for s in transform.effective_settings()
        if isinstance(s, TransformSetting) and s.default
    }


def _normalize_bool(raw: str) -> str | None:
    normalized = raw.strip().lower()
    if normalized in {"true", "1", "yes", "on"}:
        return "true"
    if normalized in {"false", "0", "no", "off"}:
        return "false"
    return None


def sanitize_transform_settings(
    transform: object,
    incoming: dict[str, str],
) -> dict[str, str]:
    allowed: dict[str, TransformSetting] = {
        s.name: s
        for s in transform.effective_settings()
        if isinstance(s, TransformSetting)
    }
    sanitized: dict[str, str] = {}
    for key, raw_value in incoming.items():
        setting = allowed.get(key)
        if setting is None:
            continue
        value = str(raw_value).strip()
        if setting.field_type in {"string", "secret"}:
            if setting.pattern and not re.match(setting.pattern, value):
                raise HTTPException(status_code=400, detail=f"Invalid value for setting '{key}'")
            if len(value) > 2000:
                raise HTTPException(status_code=400, detail=f"Value too long for setting '{key}'")
            sanitized[key] = value
        elif setting.field_type == "boolean":
            norm = _normalize_bool(value)
            if norm is None:
                raise HTTPException(status_code=400, detail=f"Invalid boolean for setting '{key}'")
            sanitized[key] = norm
        elif setting.field_type == "integer":
            try:
                parsed = int(value)
            except Exception:
                raise HTTPException(status_code=400, detail=f"Invalid integer for setting '{key}'")
            if setting.min_value is not None and parsed < int(setting.min_value):
                raise HTTPException(
                    status_code=400,
                    detail=f"Setting '{key}' is below minimum {int(setting.min_value)}",
                )
            if setting.max_value is not None and parsed > int(setting.max_value):
                raise HTTPException(
                    status_code=400,
                    detail=f"Setting '{key}' is above maximum {int(setting.max_value)}",
                )
            sanitized[key] = str(parsed)
        elif setting.field_type == "number":
            try:
                parsed_num = float(value)
            except Exception:
                raise HTTPException(status_code=400, detail=f"Invalid number for setting '{key}'")
            if setting.min_value is not None and parsed_num < setting.min_value:
                raise HTTPException(
                    status_code=400,
                    detail=f"Setting '{key}' is below minimum {setting.min_value}",
                )
            if setting.max_value is not None and parsed_num > setting.max_value:
                raise HTTPException(
                    status_code=400,
                    detail=f"Setting '{key}' is above maximum {setting.max_value}",
                )
            sanitized[key] = str(parsed_num)
        elif setting.field_type == "select":
            if setting.options and value not in setting.options:
                raise HTTPException(status_code=400, detail=f"Invalid option for setting '{key}'")
            sanitized[key] = value
        else:
            sanitized[key] = value
    return sanitized


async def resolve_transform_settings(
    transform: object,
    transform_name: str,
    user_id: UUID,
    store: TransformSettingsStore,
) -> tuple[dict[str, str], dict[str, str], dict[str, str], dict[str, str]]:
    defaults = _base_default_settings(transform)
    global_settings = strip_managed_api_key_settings(transform, await store.get_global(transform_name))
    user_settings = strip_managed_api_key_settings(transform, await store.get_user(user_id, transform_name))
    resolved = {**defaults, **global_settings, **user_settings}
    return defaults, global_settings, user_settings, sanitize_transform_settings(transform, resolved)


EventPublisher = Callable[[UUID, str], None]


class TransformExecutionService:
    """Validate, persist and execute transform runs.

    Two entry points share the same execution core (:meth:`run_prepared`):

    * :meth:`execute_enqueued` (HTTP API) stores a PENDING run and hands it to
      the in-process :mod:`ogi.engine.job_runner`, which executes it in the
      background with its own DB session.
    * :meth:`execute_direct` (AI investigator tools) runs inline and returns
      the result.

    State changes are published as ``TransformJobMessage`` JSON on the
    in-process event bus (consumed by the WebSocket endpoint).
    """

    def __init__(
        self,
        *,
        transform_engine_getter=None,
        publisher: EventPublisher | None = None,
        job_runner=None,
    ) -> None:
        self._transform_engine_getter = transform_engine_getter or get_transform_engine
        self._publish = publisher or publish_event
        self._job_runner = job_runner

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------

    def publish_job_event(
        self,
        event_type: str,
        *,
        run: TransformRun,
        result: dict | None = None,
        error: str | None = None,
    ) -> None:
        self._publish(
            run.project_id,
            TransformJobMessage(
                type=event_type,
                job_id=run.id,
                project_id=run.project_id,
                transform_name=run.transform_name,
                input_entity_id=run.input_entity_id,
                result=result,
                error=error,
                timestamp=datetime.now(timezone.utc),
            ).model_dump_json(),
        )

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------

    async def validate_and_prepare(
        self,
        *,
        transform_name: str,
        entity_id: UUID,
        project_id: UUID,
        user_id: UUID,
        config_overrides: dict[str, str],
        session: AsyncSession,
    ) -> PreparedTransform:
        entity_store = EntityStore(session)
        api_key_store = ApiKeyStore(session)
        settings_store = TransformSettingsStore(session)

        entity = await entity_store.get(entity_id)
        if entity is None:
            raise HTTPException(status_code=404, detail="Entity not found")
        if entity.project_id != project_id:
            raise HTTPException(status_code=400, detail="Entity does not belong to the project")

        transform_engine = self._transform_engine_getter()
        transform = transform_engine.get_transform(transform_name)
        if transform is None:
            raise HTTPException(status_code=400, detail=f"Transform '{transform_name}' not found")

        if not transform.can_run_on(entity):
            raise HTTPException(
                status_code=400,
                detail=f"Transform '{transform_name}' cannot run on entity type '{entity.type.value}'",
            )

        _defaults, _global_settings, _user_settings, resolved = await resolve_transform_settings(
            transform,
            transform_name,
            user_id,
            settings_store,
        )
        merged_settings = {
            **resolved,
            **sanitize_transform_settings(transform, config_overrides),
        }

        injected_services: list[str] = []
        for setting in getattr(transform, "settings", []):
            if not getattr(setting, "required", False):
                continue
            setting_name = getattr(setting, "name", "")
            if merged_settings.get(setting_name):
                continue
            if setting_name.endswith("_api_key"):
                service_name = setting_name.removesuffix("_api_key")
                if service_name:
                    stored = await api_key_store.get_key(user_id, service_name)
                    if stored:
                        merged_settings[setting_name] = stored
                        injected_services.append(service_name)
            if not merged_settings.get(setting_name):
                raise HTTPException(status_code=400, detail=f"Missing required setting '{setting_name}'")

        return PreparedTransform(
            transform_name=transform_name,
            project_id=project_id,
            user_id=user_id,
            entity=entity,
            transform=transform,
            config_payload=TransformConfig(settings=merged_settings),
            injected_services=injected_services,
        )

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    async def create_pending_run(
        self,
        *,
        prepared: PreparedTransform,
        session: AsyncSession,
    ) -> TransformRun:
        """Persist a PENDING run, audit injected API keys and publish ``job_submitted``."""
        run_store = TransformRunStore(session)
        audit_store = AuditLogStore(session)
        run = TransformRun(
            project_id=prepared.project_id,
            transform_name=prepared.transform_name,
            input_entity_id=prepared.entity.id,
            status=TransformStatus.PENDING,
        )
        await run_store.save(run)

        for service_name in prepared.injected_services:
            await audit_store.create(
                prepared.project_id,
                prepared.user_id,
                AuditLogCreate(
                    action="transform.api_key_injected",
                    resource_type="transform",
                    resource_id=prepared.transform_name,
                    details={
                        "transform_name": prepared.transform_name,
                        "run_id": str(run.id),
                        "input_entity_id": str(prepared.entity.id),
                        "service_name": service_name,
                        "injection_source": "stored_api_key",
                    },
                ),
            )

        self.publish_job_event("job_submitted", run=run)
        return run

    async def run_prepared(
        self,
        *,
        prepared: PreparedTransform,
        run: TransformRun,
        session: AsyncSession,
    ) -> dict:
        """Execute a PENDING run to completion (RUNNING -> COMPLETED/FAILED).

        Re-raises the transform's exception after marking the run FAILED.
        ``asyncio.CancelledError`` is a BaseException and deliberately not
        handled here; the job runner persists the CANCELLED state itself.
        """
        run_store = TransformRunStore(session)
        entity_store = EntityStore(session)
        edge_store = EdgeStore(session)

        run_id = run.id
        run.status = TransformStatus.RUNNING
        run = await run_store.save(run)
        self.publish_job_event("job_started", run=run)

        try:
            result = await asyncio.wait_for(
                prepared.transform.run(prepared.entity, prepared.config_payload),
                timeout=settings.transform_timeout,
            )

            # Provenance: transform output is "probable", sourced from the transform.
            fetched_at = datetime.now(timezone.utc)
            for new_entity in result.entities:
                new_entity.confidence = Confidence.PROBABLE
                new_entity.accessed_at = fetched_at
                new_entity.source = prepared.transform_name

            id_map: dict[UUID, UUID] = {}
            for new_entity in result.entities:
                saved = await entity_store.save(prepared.project_id, new_entity)
                id_map[new_entity.id] = saved.id

            for new_edge in result.edges:
                actual_source = id_map.get(new_edge.source_id, new_edge.source_id)
                actual_target = id_map.get(new_edge.target_id, new_edge.target_id)
                edge_data = EdgeCreate(
                    source_id=actual_source,
                    target_id=actual_target,
                    label=new_edge.label,
                    weight=new_edge.weight,
                    properties=new_edge.properties,
                    bidirectional=new_edge.bidirectional,
                    source_transform=new_edge.source_transform or prepared.transform_name,
                    confidence=Confidence.PROBABLE,
                    accessed_at=fetched_at,
                )
                try:
                    await edge_store.create(prepared.project_id, edge_data)
                except Exception:
                    pass  # duplicate / invalid edge: skip

            # Remap ids in the returned payload so the frontend sees stored ids.
            for entity_out in result.entities:
                entity_out.id = id_map.get(entity_out.id, entity_out.id)
                entity_out.project_id = prepared.project_id
            for edge in result.edges:
                edge.source_id = id_map.get(edge.source_id, edge.source_id)
                edge.target_id = id_map.get(edge.target_id, edge.target_id)

            result_dict = result.model_dump(mode="json")
            run.status = TransformStatus.COMPLETED
            run.result = result_dict
            run.completed_at = datetime.now(timezone.utc)
            run = await run_store.save(run)
            self.publish_job_event("job_completed", run=run, result=result_dict)
            return result_dict
        except Exception as exc:
            logger.exception("Transform execution failed for %s", run.id)
            if isinstance(exc, TimeoutError):
                error = f"Transform timed out after {settings.transform_timeout}s"
            else:
                error = str(exc) or exc.__class__.__name__
            run = await self._mark_failed(session, run_id, error) or run
            self.publish_job_event("job_failed", run=run, error=error)
            raise

    @staticmethod
    async def _mark_failed(session: AsyncSession, run_id: UUID, error: str) -> TransformRun | None:
        """Persist FAILED after rolling back whatever the transform left half-done."""
        try:
            await session.rollback()
        except Exception:
            pass
        stored = await session.get(TransformRun, run_id)
        if stored is None:
            return None
        stored.status = TransformStatus.FAILED
        stored.error = error
        stored.completed_at = datetime.now(timezone.utc)
        session.add(stored)
        await session.commit()
        await session.refresh(stored)
        return stored

    async def execute_enqueued(
        self,
        *,
        prepared: PreparedTransform,
        session: AsyncSession,
    ) -> TransformRun:
        """Store a PENDING run and schedule it on the in-process job runner."""
        from ogi.engine.job_runner import get_job_runner

        run = await self.create_pending_run(prepared=prepared, session=session)
        runner = self._job_runner or get_job_runner()
        runner.submit(prepared=prepared, run=run, service=self)
        return run

    async def execute_direct(
        self,
        *,
        prepared: PreparedTransform,
        session: AsyncSession,
    ) -> tuple[TransformRun, dict]:
        """Run inline (used by the AI investigator) and return ``(run, result)``."""
        run = await self.create_pending_run(prepared=prepared, session=session)
        result = await self.run_prepared(prepared=prepared, run=run, session=session)
        return run, result
