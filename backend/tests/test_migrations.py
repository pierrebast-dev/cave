"""Every table the models define must be created by an Alembic migration.

On PostgreSQL the schema comes only from the migrations (SQLite uses create_all), so a model
added without one works in the tests and in local SQLite mode but is missing on every fresh
PostgreSQL install. Five tables shipped that way and broke every transform run there.
"""
import ast
from pathlib import Path

from sqlmodel import SQLModel

import ogi.models  # noqa: F401  -- register all tables on SQLModel.metadata

VERSIONS_DIR = Path(__file__).resolve().parents[1] / "alembic" / "versions"


def _tables_created_by_migrations() -> set[str]:
    """Names passed as the first argument to op.create_table(...) in any migration."""
    names: set[str] = set()
    for path in VERSIONS_DIR.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "create_table"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                names.add(node.args[0].value)
    return names


def test_every_model_table_has_a_migration() -> None:
    missing = sorted(set(SQLModel.metadata.tables) - _tables_created_by_migrations())
    assert not missing, (
        f"No Alembic migration creates {missing}. Add one in backend/alembic/versions, "
        "otherwise fresh PostgreSQL installs won't have these tables."
    )


def test_sqlite_upgrade_downgrade_roundtrip_keeps_existing_rows(tmp_path) -> None:
    """0001 -> head adds provenance columns with defaults on existing rows; downgrade reverts."""
    import os
    import sqlite3
    import subprocess
    import sys

    db_path = tmp_path / "mig.db"
    env = {**os.environ, "OGI_DB_PATH": str(db_path), "OGI_USE_SQLITE": "true"}
    backend = Path(__file__).resolve().parents[1]

    def alembic(*args: str) -> None:
        subprocess.run(
            [sys.executable, "-m", "alembic", *args], cwd=backend, env=env, check=True, capture_output=True
        )

    alembic("upgrade", "0001_initial")
    con = sqlite3.connect(db_path)
    pid, e1, e2 = "a" * 32, "b" * 32, "c" * 32
    con.execute("INSERT INTO projects (id, name, description, is_public) VALUES (?, 'p', '', 0)", (pid,))
    for eid, value in ((e1, "a.example"), (e2, "b.example")):
        con.execute(
            "INSERT INTO entities (id, type, value, properties, icon, weight, notes, tags, source, origin_source,"
            " project_id) VALUES (?, 'DOMAIN', ?, '{}', '', 1, '', '[]', 'manual', 'manual', ?)",
            (eid, value, pid),
        )
    con.execute(
        "INSERT INTO edges (id, source_id, target_id, label, weight, properties, bidirectional, source_transform,"
        " project_id) VALUES (?, ?, ?, 'x', 1, '{}', 0, '', ?)",
        ("d" * 32, e1, e2, pid),
    )
    con.commit()
    con.close()

    alembic("upgrade", "head")
    con = sqlite3.connect(db_path)
    assert con.execute("SELECT confidence, source_url, source_ids FROM entities").fetchall() == [
        ("plausible", "", "[]"),
        ("plausible", "", "[]"),
    ]
    assert con.execute("SELECT confidence, notes, source_ids FROM edges").fetchall() == [("plausible", "", "[]")]
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"notes", "sources", "investigation_events", "clusters"} <= tables
    run_columns = {r[1] for r in con.execute("PRAGMA table_info(agent_runs)")}
    assert {"phase", "plan", "discoveries"} <= run_columns
    con.close()

    alembic("downgrade", "0001_initial")
    con = sqlite3.connect(db_path)
    columns = {r[1] for r in con.execute("PRAGMA table_info(entities)")}
    assert "confidence" not in columns
    assert con.execute("SELECT COUNT(*) FROM entities").fetchone() == (2,)
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "notes" not in tables
    assert "clusters" not in tables
    con.close()


def test_startup_upgrades_legacy_sqlite_file_without_alembic_version(tmp_path) -> None:
    """A step-1 SQLite file (create_all only, no alembic_version) is adopted and upgraded at startup.

    Regression: create_all never adds columns, so such a file used to fail with
    "no such column: entities.confidence" after the step-2 schema change.
    """
    import os
    import sqlite3
    import subprocess
    import sys

    db_path = tmp_path / "legacy.db"
    env = {**os.environ, "OGI_DB_PATH": str(db_path), "OGI_USE_SQLITE": "true"}
    backend = Path(__file__).resolve().parents[1]

    # Build the 0001 schema, then drop alembic_version to mimic a create_all-only file.
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "0001_initial"], cwd=backend, env=env,
                   check=True, capture_output=True)
    con = sqlite3.connect(db_path)
    con.execute("DROP TABLE alembic_version")
    # Real-world case: create_all already created a new step-2 table (but could
    # not add the new columns to existing tables) before the migration ran.
    con.execute("CREATE TABLE investigation_events (id CHAR(32) PRIMARY KEY)")
    con.execute("INSERT INTO projects (id, name, description, is_public) VALUES (?, 'p', '', 0)", ("a" * 32,))
    con.commit()
    con.close()

    script = "import asyncio; from ogi.db import database as d; asyncio.run(d.init_db()); asyncio.run(d.close_db())"
    subprocess.run([sys.executable, "-c", script], cwd=backend, env=env, check=True, capture_output=True)

    con = sqlite3.connect(db_path)
    columns = {row[1] for row in con.execute("PRAGMA table_info(entities)")}
    version = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    projects = con.execute("SELECT count(*) FROM projects").fetchone()[0]
    con.close()
    assert "confidence" in columns
    assert version == "0004_agent_pipeline"
    assert projects == 1


def test_startup_stamps_new_sqlite_file_at_head(tmp_path) -> None:
    import os
    import sqlite3
    import subprocess
    import sys

    db_path = tmp_path / "new.db"
    env = {**os.environ, "OGI_DB_PATH": str(db_path), "OGI_USE_SQLITE": "true"}
    backend = Path(__file__).resolve().parents[1]
    script = "import asyncio; from ogi.db import database as d; asyncio.run(d.init_db()); asyncio.run(d.close_db())"
    subprocess.run([sys.executable, "-c", script], cwd=backend, env=env, check=True, capture_output=True)
    con = sqlite3.connect(db_path)
    assert con.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0004_agent_pipeline"
    con.close()
