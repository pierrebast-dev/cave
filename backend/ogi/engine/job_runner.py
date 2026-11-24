"""In-process background runner for transform jobs.

Replaces the former Redis + RQ worker. ``POST /transforms/{name}/run`` stores a
PENDING ``TransformRun`` and calls :meth:`JobRunner.submit`, which schedules the
execution as an ``asyncio`` task on the API server's event loop.

Design notes (critical spots):

* **Bounded concurrency** - every job acquires ``self._semaphore`` (size
  ``settings.max_concurrent_transforms``) before running, so a burst of
  submissions queues up as PENDING instead of hammering remote services.
* **Own DB session** - the request session that created the run is closed as
  soon as the HTTP response is sent, so each job opens a fresh session from
  ``ogi.db.database.async_session_maker``.
* **Cancellation** - ``self._tasks`` maps run_id -> Task. :meth:`cancel` calls
  ``task.cancel()``; the ``CancelledError`` handler persists CANCELLED and
  publishes ``job_cancelled``. Works whether the job is waiting for the
  semaphore or already running.
* **Timeout** - enforced inside ``TransformExecutionService.run_prepared`` via
  ``asyncio.wait_for(..., settings.transform_timeout)``.
* **Stopping** - :meth:`stop` cancels outstanding tasks; on the next start
  ``main._recover_stale_jobs`` marks leftover RUNNING/PENDING runs FAILED.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING
from uuid import UUID

from ogi.config import settings
from ogi.models import TransformRun, TransformStatus

if TYPE_CHECKING:
    from ogi.engine.transform_execution_service import (
        PreparedTransform,
        TransformExecutionService,
    )

logger = logging.getLogger("ogi.jobs")


class JobRunner:
    def __init__(self, max_concurrent: int | None = None) -> None:
        self._max_concurrent = max(1, int(max_concurrent or settings.max_concurrent_transforms))
        self._semaphore: asyncio.Semaphore | None = None
        self._tasks: dict[UUID, asyncio.Task[None]] = {}

    def _get_semaphore(self) -> asyncio.Semaphore:
        # Created lazily so it binds to the running event loop.
        if self._semaphore is None:
            self._semaphore = asyncio.Semaphore(self._max_concurrent)
        return self._semaphore

    @property
    def active_run_ids(self) -> set[UUID]:
        return set(self._tasks)

    def is_tracked(self, run_id: UUID) -> bool:
        return run_id in self._tasks

    def submit(
        self,
        *,
        prepared: PreparedTransform,
        run: TransformRun,
        service: TransformExecutionService,
    ) -> asyncio.Task[None]:
        """Schedule ``run`` for background execution and return its task."""
        run_id = run.id
        task = asyncio.create_task(
            self._execute(prepared=prepared, run_id=run_id, service=service),
            name=f"transform-{run_id}",
        )
        self._tasks[run_id] = task
        task.add_done_callback(lambda _t: self._tasks.pop(run_id, None))
        return task

    async def _execute(
        self,
        *,
        prepared: PreparedTransform,
        run_id: UUID,
        service: TransformExecutionService,
    ) -> None:
        from ogi.db import database as db_module

        try:
            async with self._get_semaphore():
                if db_module.async_session_maker is None:
                    raise RuntimeError("Database not initialized")
                async with db_module.async_session_maker() as session:
                    stored = await session.get(TransformRun, run_id)
                    if stored is None or stored.status != TransformStatus.PENDING:
                        # Cancelled (or otherwise finalised) before it started.
                        return
                    try:
                        await service.run_prepared(prepared=prepared, run=stored, session=session)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        # Already persisted as FAILED and published by run_prepared.
                        pass
        except asyncio.CancelledError:
            # Cancellation targets this job only: persist it and swallow.
            await self._mark_cancelled(run_id, service)
        except Exception:
            logger.exception("Transform job %s crashed outside execution", run_id)

    async def _mark_cancelled(self, run_id: UUID, service: TransformExecutionService) -> None:
        from ogi.db import database as db_module

        if db_module.async_session_maker is None:
            return
        try:
            async with db_module.async_session_maker() as session:
                stored = await session.get(TransformRun, run_id)
                if stored is None:
                    return
                if stored.status in (TransformStatus.PENDING, TransformStatus.RUNNING):
                    stored.status = TransformStatus.CANCELLED
                    stored.completed_at = datetime.now(timezone.utc)
                    session.add(stored)
                    await session.commit()
                    await session.refresh(stored)
                    service.publish_job_event("job_cancelled", run=stored)
        except Exception:
            logger.exception("Failed to persist cancellation of run %s", run_id)

    async def cancel(self, run_id: UUID, wait_timeout: float = 5.0) -> bool:
        """Cancel a tracked job. Returns False when no live task exists for ``run_id``.

        Waits (bounded) for the task to finish so the CANCELLED state is
        persisted by the time this returns.
        """
        task = self._tasks.get(run_id)
        if task is None or task.done():
            return False
        task.cancel()
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=wait_timeout)
        except (asyncio.CancelledError, TimeoutError):
            pass
        except Exception:
            logger.exception("Cancelled transform job %s raised", run_id)
        return True

    async def wait(self, run_id: UUID, timeout: float | None = None) -> None:
        """Wait for a tracked job to finish (mostly for tests)."""
        task = self._tasks.get(run_id)
        if task is not None:
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout)

    async def stop(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._semaphore = None


_job_runner: JobRunner | None = None


def get_job_runner() -> JobRunner:
    global _job_runner
    if _job_runner is None:
        _job_runner = JobRunner()
    return _job_runner


def reset_job_runner(runner: JobRunner | None = None) -> JobRunner:
    """Install a fresh runner (app startup / tests)."""
    global _job_runner
    _job_runner = runner or JobRunner()
    return _job_runner
