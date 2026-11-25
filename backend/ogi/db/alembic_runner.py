"""Bring the database schema to the latest Alembic revision.

Used at startup for SQLite files and by ``python -m ogi.db.alembic_runner``
(Docker entrypoint) for PostgreSQL.

Why SQLite needs this too: ``SQLModel.metadata.create_all`` only creates
missing *tables*; it never adds new *columns* to an existing table. A database
created by an older version would therefore break after a schema change.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from alembic import command
from alembic.config import Config

from ogi.config import settings

# Revision matching the schema that step-1 SQLite databases were created with
# (before Alembic was applied to SQLite). Used to adopt those files.
BASELINE_REVISION = "0001_initial"


def _alembic_config() -> Config:
    root = Path(__file__).resolve().parents[2]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "alembic"))
    return cfg


def _sqlite_state(db_path: Path) -> tuple[bool, bool]:
    """Return (has_app_tables, has_alembic_version) for a SQLite file."""
    import sqlite3

    if not db_path.exists():
        return False, False
    with sqlite3.connect(db_path) as conn:
        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return "projects" in names, "alembic_version" in names


def prepare_sqlite_file() -> str:
    """Upgrade an existing SQLite file before ``create_all`` runs.

    Returns what was done: "new" (empty/missing file: caller creates the schema
    and stamps head), "upgraded", or "skipped" (in-memory DB).
    """
    if settings.database_path == ":memory:":
        return "skipped"
    has_tables, has_version = _sqlite_state(settings.abs_database_path)
    if not has_tables:
        return "new"
    cfg = _alembic_config()
    if not has_version:
        # Legacy file created by create_all only: it matches the baseline schema.
        command.stamp(cfg, BASELINE_REVISION)
    command.upgrade(cfg, "head")
    return "upgraded"


def stamp_head() -> None:
    command.stamp(_alembic_config(), "head")


async def upgrade_to_head() -> None:
    """Upgrade the PostgreSQL schema to the latest revision (no-op for SQLite)."""
    if settings.use_sqlite:
        return
    await asyncio.to_thread(command.upgrade, _alembic_config(), "head")


def main() -> None:
    asyncio.run(upgrade_to_head())


if __name__ == "__main__":
    main()
