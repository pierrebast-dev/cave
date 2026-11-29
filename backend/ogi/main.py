import os
import asyncio
import logging
import traceback
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse

from ogi.config import settings
from ogi.db.database import init_db, close_db
from ogi.engine.entity_registry import EntityRegistry
from ogi.engine.job_runner import reset_job_runner
from ogi.engine.transform_engine import TransformEngine
from ogi.api.dependencies import init_transform_engine, init_entity_registry
from ogi.api.router import api_router
from ogi.services.bulk import BulkValidationError
from ogi.version import get_runtime_ogi_version

# Configure logging so all errors are visible in the terminal
# OGI_LOG_LEVEL=DEBUG for verbose logs; INFO keeps SQL and HTTP-client noise out.
logging.basicConfig(level=os.environ.get("OGI_LOG_LEVEL", "INFO").upper())
logging.getLogger("aiosqlite").setLevel(logging.WARNING)
logger = logging.getLogger("ogi")


async def _run_startup_migrations() -> None:
    """Run Alembic migrations for non-SQLite app startups when enabled."""
    if settings.use_sqlite or not settings.auto_run_migrations:
        return

    from ogi.db.alembic_runner import upgrade_to_head

    await upgrade_to_head()


async def _recover_stale_jobs() -> None:
    """Mark any RUNNING/PENDING transform runs as FAILED on startup.

    If the server crashed while jobs were in progress, those runs will never
    complete.  This prevents them from appearing stuck in the UI forever.
    """
    from ogi.db import database as db_module
    from ogi.models import TransformStatus
    from sqlmodel import select, or_
    from datetime import datetime, timezone

    if db_module.async_session_maker is None:
        return
    try:
        async with db_module.async_session_maker() as session:
            from ogi.models.transform import TransformRun
            stmt = select(TransformRun).where(
                or_(
                    TransformRun.status == TransformStatus.RUNNING,
                    TransformRun.status == TransformStatus.PENDING,
                )
            )
            result = await session.execute(stmt)
            stale_runs = list(result.scalars().all())
            for run in stale_runs:
                run.status = TransformStatus.FAILED
                run.error = "Server restarted while job was in progress"
                run.completed_at = datetime.now(timezone.utc)
                session.add(run)
            if stale_runs:
                await session.commit()
                logger.info("Recovered %d stale transform runs", len(stale_runs))
    except Exception:
        logger.exception("Failed to recover stale jobs")


async def _run_agent_worker(transform_engine: TransformEngine) -> None:
    """Run the AI Investigator poll loop inside the API process.

    Formerly a separate ``python -m ogi.agent.run_worker`` process talking to
    Redis; events now go to the in-process bus.
    """
    import os
    import socket
    import uuid

    from ogi.agent.context import AgentContextBuilder
    from ogi.agent.llm_provider import build_llm_provider_for_run
    from ogi.agent.orchestrator import AgentOrchestrator, poll_orchestrator
    from ogi.agent.tool_implementations import build_default_tool_registry
    from ogi.db import database as db_module
    from ogi.engine.transform_execution_service import TransformExecutionService

    if db_module.async_session_maker is None:
        raise RuntimeError("Database session factory not initialized")
    session_factory = db_module.async_session_maker

    execution_service = TransformExecutionService(
        transform_engine_getter=lambda: transform_engine,
    )
    tool_registry = build_default_tool_registry(
        transform_engine=transform_engine,
        transform_execution_service=execution_service,
    )
    context_builder = AgentContextBuilder(
        transform_lister=lambda entity: [t.name for t in transform_engine.list_for_entity(entity)],
    )
    worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4()}"
    logger.info("Starting in-process AI Investigator worker %s", worker_id)

    await poll_orchestrator(
        orchestrator_factory=lambda: AgentOrchestrator(
            session_factory=session_factory,
            worker_id=worker_id,
            llm_provider_factory=lambda session, run: build_llm_provider_for_run(session=session, run=run),
            tool_registry=tool_registry,
            context_builder=context_builder,
        )
    )


async def _cancel_task(task: asyncio.Task | None) -> None:  # type: ignore[type-arg]
    if task is None:
        return
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    await _run_startup_migrations()

    # Startup DB connection (also ensures the local user row exists)
    await init_db()

    if settings.api_token:
        logger.info("API token protection is enabled for /api/v1")
    else:
        logger.info("API token protection is disabled (OGI_API_TOKEN unset): trusted local use only")

    registry = EntityRegistry.instance()
    init_entity_registry(registry)

    transform_engine = TransformEngine()
    transform_engine.auto_discover()
    init_transform_engine(transform_engine)

    # Runs left PENDING/RUNNING by a previous process can never finish.
    await _recover_stale_jobs()
    job_runner = reset_job_runner()

    agent_task: asyncio.Task | None = None  # type: ignore[type-arg]
    if settings.agent_worker_enabled:
        agent_task = asyncio.create_task(_run_agent_worker(transform_engine), name="agent-worker")

    yield

    # Shutdown
    await _cancel_task(agent_task)
    await job_runner.stop()
    await close_db()


app = FastAPI(
    title="Cave",
    description=(
        "A visual brain for an OSINT AI agent. Fork of OGI (OpenGraph Intel), AGPL-3.0. "
        "Source code: https://github.com/pierrebast-dev/cave"
    ),
    version=get_runtime_ogi_version(),
    lifespan=lifespan,
)

app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts or ["localhost"])
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

settings.abs_media_path.mkdir(parents=True, exist_ok=True)

app.include_router(api_router)


def _error_response(
    status_code: int,
    code: str,
    message: str,
    details: object | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    payload: dict[str, object] = {
        "error": {
            "code": code,
            "message": message,
        }
    }
    if details is not None:
        payload["error"]["details"] = details  # type: ignore[index]
    return JSONResponse(status_code=status_code, content=payload, headers=headers)


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    detail = exc.detail
    if exc.status_code == 500 and not settings.expose_error_details:
        message = "Internal Server Error. Please try again later."
        details = None
    elif isinstance(detail, str):
        message = detail
        details: object | None = None
    else:
        message = "Request failed"
        details = detail
    return _error_response(
        status_code=exc.status_code,
        code=f"HTTP_{exc.status_code}",
        message=message,
        details=details,
        headers=exc.headers,
    )


@app.exception_handler(BulkValidationError)
async def bulk_validation_exception_handler(request: Request, exc: BulkValidationError) -> JSONResponse:
    return _error_response(
        status_code=422,
        code="BULK_VALIDATION_ERROR",
        message="Bulk payload rejected; nothing was written",
        details=exc.as_payload(),
    )


def _json_safe_errors(errors: list[dict]) -> list[dict]:
    """Pydantic puts the raised exception in ``ctx.error`` for custom validators; stringify it."""
    out: list[dict] = []
    for err in errors:
        ctx = err.get("ctx")
        if isinstance(ctx, dict):
            err = {**err, "ctx": {k: (str(v) if isinstance(v, BaseException) else v) for k, v in ctx.items()}}
        out.append(err)
    return out


@app.exception_handler(RequestValidationError)
async def request_validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    return _error_response(
        status_code=422,
        code="VALIDATION_ERROR",
        message="Request validation failed",
        details=_json_safe_errors(exc.errors()),
    )


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Catch-all: log the full traceback so 500s are never silent."""
    logger.error("Unhandled exception on %s %s", request.method, request.url)
    logger.error(traceback.format_exc())
    details: dict[str, str] | None = None
    if settings.expose_error_details:
        details = {
            "type": exc.__class__.__name__,
            "message": str(exc),
        }
    return _error_response(
        status_code=500,
        code="INTERNAL_SERVER_ERROR",
        message="Internal Server Error. Please try again later. If the issue persists, contact support.",
        details=details,
    )


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
