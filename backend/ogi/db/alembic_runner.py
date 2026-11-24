"""Apply Alembic migrations to the PostgreSQL database (``python -m ogi.db.alembic_runner``).

SQLite (the default) is bootstrapped with ``SQLModel.metadata.create_all`` in
``ogi.db.database.init_db`` and does not need this.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from alembic import command
from alembic.config import Config

from ogi.config import settings


def _alembic_config() -> Config:
    root = Path(__file__).resolve().parents[2]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "alembic"))
    return cfg


async def upgrade_to_head() -> None:
    """Upgrade the PostgreSQL schema to the latest revision (no-op for SQLite)."""
    if settings.use_sqlite:
        return
    await asyncio.to_thread(command.upgrade, _alembic_config(), "head")


def main() -> None:
    asyncio.run(upgrade_to_head())


if __name__ == "__main__":
    main()
