from typing import AsyncGenerator

from sqlalchemy.ext.asyncio import create_async_engine, AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy import event, pool
from sqlmodel import SQLModel

from ogi.config import settings

# Import all models so SQLModel.metadata knows about them for create_all
import ogi.models.project  # noqa: F401
import ogi.models.entity  # noqa: F401
import ogi.models.edge  # noqa: F401
import ogi.models.auth  # noqa: F401
import ogi.models.transform  # noqa: F401
import ogi.models.api_key  # noqa: F401
import ogi.models.transform_settings  # noqa: F401
import ogi.models.eventing  # noqa: F401
import ogi.models.note  # noqa: F401
import ogi.models.source  # noqa: F401
import ogi.models.investigation_event  # noqa: F401
import ogi.models.cluster  # noqa: F401
import ogi.models.resolution  # noqa: F401
import ogi.agent.models  # noqa: F401
import ogi.agent.settings_models  # noqa: F401

engine: AsyncEngine | None = None


def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:  # type: ignore[no-untyped-def]
    """SQLite ignores ON DELETE CASCADE unless foreign keys are enabled per connection."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()

async_session_maker: async_sessionmaker[AsyncSession] | None = None

async def init_db() -> None:
    global engine, async_session_maker

    if settings.use_sqlite:
        if settings.database_path == ":memory:":
            db_url = "sqlite+aiosqlite:///:memory:"
        else:
            db_url = f"sqlite+aiosqlite:///{settings.abs_database_path}"
        engine = create_async_engine(db_url, echo=False)
        event.listen(engine.sync_engine, "connect", _enable_sqlite_foreign_keys)
    else:
        db_url = settings.database_url
        if db_url and db_url.startswith("postgresql://"):
            db_url = db_url.replace("postgresql://", "postgresql+asyncpg://", 1)
            
            # asyncpg does not understand pooler query arguments such as ?pgbouncer=true
            if "?" in db_url:
                base, query = db_url.split("?", 1)
                params = [p for p in query.split("&") if not p.startswith("pgbouncer=")]
                if params:
                    db_url = f"{base}?{'&'.join(params)}"
                else:
                    db_url = base

        import uuid
        engine = create_async_engine(
            db_url,
            echo=False,
            poolclass=pool.NullPool,
            connect_args={
                "prepared_statement_name_func": lambda: f"__asyncpg_{uuid.uuid4()}__",
                "prepared_statement_cache_size": 0,  # Required behind PgBouncer-style poolers
                "statement_cache_size": 0
            }
        )

    # SQLite remains lightweight and self-bootstrapping for tests/local mode.
    # PostgreSQL schema evolution is handled by Alembic during startup/deploy.
    if settings.use_sqlite:
        # Existing files are migrated with Alembic first (create_all cannot add
        # columns); brand-new files get create_all and are stamped at head.
        import asyncio

        from ogi.db import alembic_runner

        sqlite_state = await asyncio.to_thread(alembic_runner.prepare_sqlite_file)
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)
        if sqlite_state == "new":
            await asyncio.to_thread(alembic_runner.stamp_head)

        # Step 6: FTS5 search index + sync triggers (created/rebuilt when missing or stale).
        from ogi.store.search_store import ensure_search_index

        async with engine.begin() as conn:
            await ensure_search_index(conn)

    async_session_maker = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )

    await ensure_local_user()


async def ensure_local_user() -> None:
    """Create the single implicit local user's ``profiles`` row if missing.

    Tables such as api_keys / agent_user_settings / projects reference
    ``profiles.id``; PostgreSQL enforces those foreign keys, so the row must
    exist before anything is written for LOCAL_USER_ID.
    """
    from sqlalchemy.exc import IntegrityError

    from ogi.local_user import LOCAL_USER_EMAIL, LOCAL_USER_ID
    from ogi.models.auth import UserProfile

    if async_session_maker is None:
        return
    async with async_session_maker() as session:
        if await session.get(UserProfile, LOCAL_USER_ID) is not None:
            return
        session.add(UserProfile(id=LOCAL_USER_ID, email=LOCAL_USER_EMAIL, display_name="Local user"))
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()


async def close_db() -> None:
    global engine
    if engine is not None:
        await engine.dispose()
        engine = None


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    if async_session_maker is None:
        raise RuntimeError("Database not initialized")
    async with async_session_maker() as session:
        yield session
