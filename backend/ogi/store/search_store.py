"""Global full-text search (docs/STEP6-SPEC.md §2).

SQLite (default): an FTS5 index kept in sync by **triggers**, so every write path
(ORM CRUD, bulk import, cascades, merges, raw SQL) updates it in the same
transaction without application code having to remember it.

    entities / notes / sources / clusters
            │  AFTER INSERT / UPDATE / DELETE triggers
            ▼
    search_docs  (plain table: kind, item_id, project_id, entity_id, title, body)
            │  external-content triggers
            ▼
    search_fts   (FTS5, content='search_docs', unicode61 remove_diacritics 2)

The tables are not SQLModel models: they are created at startup by
:func:`ensure_search_index` (``CREATE ... IF NOT EXISTS``) and rebuilt when the
document count does not match the source tables (fresh index, or a file written
by an older version). PostgreSQL has no FTS tables: :class:`SearchStore` falls back
to ``ILIKE`` over the same fields.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import String, cast, or_, select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from ogi.models.cluster import Cluster
from ogi.models.entity import Entity
from ogi.models.note import Note
from ogi.models.project import Project
from ogi.models.source import Source

logger = logging.getLogger(__name__)

SEARCH_KINDS = ("entity", "note", "source", "cluster")
DEFAULT_SEARCH_LIMIT = 20
MAX_SEARCH_LIMIT = 100
SNIPPET_TOKENS = 12
_HL_OPEN = "\x02"
_HL_CLOSE = "\x03"
_TOKEN_RE = re.compile(r"[\w@.+\-']+", re.UNICODE)

# Text of a JSON document's scalar leaves ('' for invalid JSON so a write never fails).
def _json_text(column: str) -> str:
    return (
        f"CASE WHEN json_valid({column}) THEN coalesce((SELECT group_concat(value, ' ') FROM json_tree({column}) "
        f"WHERE type IN ('text', 'integer', 'real')), '') ELSE '' END"
    )


_ENTITY_BODY = (
    f"{_json_text('NEW.properties')} || ' ' || {_json_text('NEW.tags')} || ' ' || coalesce(NEW.notes, '')"
)

# (kind, table, title expr, body expr, entity_id expr, entity_type expr)
_SOURCES: tuple[tuple[str, str, str, str, str, str], ...] = (
    ("entity", "entities", "NEW.value", _ENTITY_BODY, "NEW.id", "NEW.type"),
    ("note", "notes", "''", "coalesce(NEW.body, '')", "NEW.entity_id", "NULL"),
    (
        "source",
        "sources",
        "CASE WHEN coalesce(NEW.title, '') = '' THEN NEW.url ELSE NEW.title END",
        "NEW.url || ' ' || coalesce(NEW.publisher, '') || ' ' || coalesce(NEW.notes, '')",
        "NULL",
        "NULL",
    ),
    ("cluster", "clusters", "NEW.name", "coalesce(NEW.notes, '')", "NULL", "NULL"),
)

_DDL: tuple[str, ...] = (
    """CREATE TABLE IF NOT EXISTS search_docs (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL,
        item_id TEXT NOT NULL,
        project_id TEXT NOT NULL,
        entity_id TEXT,
        entity_type TEXT,
        title TEXT NOT NULL DEFAULT '',
        body TEXT NOT NULL DEFAULT ''
    )""",
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_search_docs_item ON search_docs (kind, item_id)",
    "CREATE INDEX IF NOT EXISTS ix_search_docs_project ON search_docs (project_id)",
    """CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(
        title, body, content='search_docs', content_rowid='id',
        tokenize='unicode61 remove_diacritics 2'
    )""",
    """CREATE TRIGGER IF NOT EXISTS search_docs_ai AFTER INSERT ON search_docs BEGIN
        INSERT INTO search_fts(rowid, title, body) VALUES (new.id, new.title, new.body);
    END""",
    """CREATE TRIGGER IF NOT EXISTS search_docs_ad AFTER DELETE ON search_docs BEGIN
        INSERT INTO search_fts(search_fts, rowid, title, body) VALUES ('delete', old.id, old.title, old.body);
    END""",
    """CREATE TRIGGER IF NOT EXISTS search_docs_au AFTER UPDATE ON search_docs BEGIN
        INSERT INTO search_fts(search_fts, rowid, title, body) VALUES ('delete', old.id, old.title, old.body);
        INSERT INTO search_fts(rowid, title, body) VALUES (new.id, new.title, new.body);
    END""",
)


def _source_ddl() -> list[str]:
    statements: list[str] = []
    for kind, table, title, body, entity_id, entity_type in _SOURCES:
        insert = (
            "INSERT INTO search_docs(kind, item_id, project_id, entity_id, entity_type, title, body) "
            f"VALUES ('{kind}', NEW.id, NEW.project_id, {entity_id}, {entity_type}, {title}, {body});"
        )
        statements.append(
            f"CREATE TRIGGER IF NOT EXISTS search_{table}_ai AFTER INSERT ON {table} BEGIN {insert} END"
        )
        statements.append(
            f"CREATE TRIGGER IF NOT EXISTS search_{table}_au AFTER UPDATE ON {table} BEGIN "
            f"DELETE FROM search_docs WHERE kind = '{kind}' AND item_id = OLD.id; {insert} END"
        )
        statements.append(
            f"CREATE TRIGGER IF NOT EXISTS search_{table}_ad AFTER DELETE ON {table} BEGIN "
            f"DELETE FROM search_docs WHERE kind = '{kind}' AND item_id = OLD.id; END"
        )
    return statements


def _rebuild_statements() -> list[str]:
    statements = ["DELETE FROM search_docs"]
    for kind, table, title, body, entity_id, entity_type in _SOURCES:
        def bare(expr: str) -> str:
            return expr.replace("NEW.", "")

        statements.append(
            "INSERT INTO search_docs(kind, item_id, project_id, entity_id, entity_type, title, body) "
            f"SELECT '{kind}', id, project_id, {bare(entity_id)}, {bare(entity_type)}, {bare(title)}, {bare(body)} "
            f"FROM {table}"
        )
    statements.append("INSERT INTO search_fts(search_fts) VALUES ('rebuild')")
    return statements


async def _scalar(conn: AsyncConnection, sql: str) -> Any:
    return (await conn.execute(text(sql))).scalar()


async def fts5_available(conn: AsyncConnection) -> bool:
    try:
        rows = (await conn.execute(text("PRAGMA compile_options"))).scalars().all()
    except Exception:  # pragma: no cover - non-SQLite
        return False
    return any(str(r).upper() == "ENABLE_FTS5" for r in rows)


async def ensure_search_index(conn: AsyncConnection, *, force_rebuild: bool = False) -> str:
    """Create the FTS tables/triggers if missing; rebuild when out of sync.

    Returns ``"ready"`` (in sync), ``"rebuilt"`` or ``"unavailable"`` (no FTS5).
    """
    if conn.dialect.name != "sqlite":
        return "unavailable"
    if not await fts5_available(conn):
        logger.warning("SQLite was built without FTS5: search falls back to LIKE")
        return "unavailable"
    for statement in (*_DDL, *_source_ddl()):
        await conn.execute(text(statement))
    expected = 0
    for _kind, table, *_rest in _SOURCES:
        expected += int(await _scalar(conn, f"SELECT count(*) FROM {table}") or 0)
    indexed = int(await _scalar(conn, "SELECT count(*) FROM search_docs") or 0)
    if not force_rebuild and indexed == expected:
        return "ready"
    for statement in _rebuild_statements():
        await conn.execute(text(statement))
    logger.info("Search index rebuilt (%d documents)", expected)
    return "rebuilt"


# ── Querying ─────────────────────────────────────────────────────────────────


@dataclass
class SearchHit:
    kind: str
    id: UUID
    project_id: UUID
    title: str
    snippet: str
    highlights: list[tuple[int, int]] = field(default_factory=list)
    entity_id: UUID | None = None
    entity_type: str | None = None
    relationship_id: UUID | None = None
    score: float = 0.0
    project_name: str | None = None


def query_terms(query: str) -> list[str]:
    """Words of a user query (FTS syntax characters dropped), at most 8."""
    return [t for t in (m.strip(".-'") for m in _TOKEN_RE.findall(query or "")) if t][:8]


def fts_match_expression(query: str) -> str | None:
    """``jean dup`` -> ``"jean"* AND "dup"*`` (prefix match on every word)."""
    terms = query_terms(query)
    if not terms:
        return None
    return " AND ".join('"' + t.replace('"', '""') + '"*' for t in terms)


def split_highlights(marked: str) -> tuple[str, list[tuple[int, int]]]:
    """Strip the internal highlight markers, returning plain text + [start, end) ranges."""
    out: list[str] = []
    ranges: list[tuple[int, int]] = []
    start: int | None = None
    length = 0
    for ch in marked:
        if ch == _HL_OPEN:
            start = length
        elif ch == _HL_CLOSE:
            if start is not None and length > start:
                ranges.append((start, length))
            start = None
        else:
            out.append(ch)
            length += 1
    return "".join(out), ranges


def plain_snippet(textvalue: str, terms: list[str], width: int = 90) -> tuple[str, list[tuple[int, int]]]:
    """Window of ``textvalue`` around the first term + highlight ranges (LIKE fallback)."""
    textvalue = " ".join((textvalue or "").split())
    if not textvalue:
        return "", []
    lowered = textvalue.lower()
    positions = [(lowered.find(t.lower()), len(t)) for t in terms]
    positions = [(p, n) for p, n in positions if p >= 0]
    if not positions:
        snippet = textvalue[:width] + ("…" if len(textvalue) > width else "")
        return snippet, []
    first = min(p for p, _ in positions)
    begin = max(0, first - width // 3)
    end = min(len(textvalue), begin + width)
    prefix = "…" if begin > 0 else ""
    suffix = "…" if end < len(textvalue) else ""
    window = textvalue[begin:end]
    ranges: list[tuple[int, int]] = []
    low_window = window.lower()
    for t in terms:
        idx = low_window.find(t.lower())
        while idx >= 0:
            ranges.append((idx + len(prefix), idx + len(prefix) + len(t)))
            idx = low_window.find(t.lower(), idx + len(t))
    return prefix + window + suffix, sorted(set(ranges))


def _uuid(value: Any) -> UUID | None:
    if value is None or value == "":
        return None
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except ValueError:
        return None


class SearchStore:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _has_fts(self) -> bool:
        if self.session.bind is None or self.session.bind.dialect.name != "sqlite":
            return False
        row = await self.session.execute(
            text("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'search_fts'")
        )
        return row.first() is not None

    async def search(
        self,
        query: str,
        *,
        project_id: UUID | None = None,
        kinds: list[str] | None = None,
        limit: int = DEFAULT_SEARCH_LIMIT,
    ) -> list[SearchHit]:
        """Hits for ``query`` in one investigation (or all when ``project_id`` is None)."""
        kinds = [k for k in (kinds or list(SEARCH_KINDS)) if k in SEARCH_KINDS]
        if not query_terms(query) or not kinds:
            return []
        limit = max(1, min(limit, MAX_SEARCH_LIMIT))
        if await self._has_fts():
            hits = await self._search_fts(query, project_id, kinds, limit)
        else:
            hits = await self._search_like(query, project_id, kinds, limit)
        await self._attach_context(hits, with_project_names=project_id is None)
        return hits

    async def _search_fts(
        self, query: str, project_id: UUID | None, kinds: list[str], limit: int
    ) -> list[SearchHit]:
        match = fts_match_expression(query)
        params: dict[str, Any] = {"match": match, "limit": limit}
        where = ["search_fts MATCH :match"]
        if project_id is not None:
            where.append("d.project_id = :pid")
            params["pid"] = project_id.hex
        kind_params = []
        for i, kind in enumerate(kinds):
            params[f"k{i}"] = kind
            kind_params.append(f":k{i}")
        where.append(f"d.kind IN ({', '.join(kind_params)})")
        # Title hits weigh 10x body hits; entities first on ties.
        sql = f"""
            SELECT d.kind, d.item_id, d.project_id, d.entity_id, d.entity_type, d.title,
                   snippet(search_fts, 0, :o, :c, '…', {SNIPPET_TOKENS}) AS title_snip,
                   snippet(search_fts, 1, :o, :c, '…', {SNIPPET_TOKENS}) AS body_snip,
                   bm25(search_fts, 10.0, 1.0) AS rank
            FROM search_fts JOIN search_docs d ON d.id = search_fts.rowid
            WHERE {' AND '.join(where)}
            ORDER BY rank, CASE d.kind WHEN 'entity' THEN 0 WHEN 'cluster' THEN 1 ELSE 2 END
            LIMIT :limit
        """
        params.update({"o": _HL_OPEN, "c": _HL_CLOSE})
        rows = (await self.session.execute(text(sql), params)).all()
        hits: list[SearchHit] = []
        for kind, item_id, pid, entity_id, entity_type, title, title_snip, body_snip, rank in rows:
            marked = body_snip if _HL_OPEN in (body_snip or "") else (title_snip or body_snip or "")
            if kind == "entity" and _HL_OPEN in (title_snip or "") and _HL_OPEN not in (body_snip or ""):
                marked = title_snip
            snippet, ranges = split_highlights(marked or "")
            hits.append(
                SearchHit(
                    kind=kind,
                    id=_uuid(item_id),  # type: ignore[arg-type]
                    project_id=_uuid(pid),  # type: ignore[arg-type]
                    title=title or "",
                    snippet=snippet,
                    highlights=ranges,
                    entity_id=_uuid(entity_id),
                    entity_type=_entity_type_value(entity_type),
                    score=round(-float(rank or 0.0), 4),
                )
            )
        return hits

    async def _search_like(
        self, query: str, project_id: UUID | None, kinds: list[str], limit: int
    ) -> list[SearchHit]:
        """Portable fallback (PostgreSQL, SQLite without FTS5): every word must match (ILIKE)."""
        terms = query_terms(query)
        hits: list[SearchHit] = []

        def scoped(stmt, model):  # type: ignore[no-untyped-def]
            return stmt.where(model.project_id == project_id) if project_id is not None else stmt

        if "entity" in kinds:
            fields = (Entity.value, cast(Entity.properties, String), cast(Entity.tags, String), Entity.notes)
            stmt = select(Entity)
            for t in terms:
                stmt = stmt.where(or_(*(f.ilike(f"%{t}%") for f in fields)))
            for e in (await self.session.execute(scoped(stmt, Entity).limit(limit))).scalars():
                in_title = all(t.lower() in e.value.lower() for t in terms)
                body = " ".join(_leaves(e.properties)) + " " + " ".join(e.tags or []) + " " + (e.notes or "")
                snippet, ranges = plain_snippet(e.value if in_title else body, terms)
                hits.append(SearchHit("entity", e.id, e.project_id, e.value, snippet, ranges,
                                      entity_id=e.id, entity_type=_entity_type_value(e.type),
                                      score=2.0 if in_title else 1.0))
        if "note" in kinds:
            stmt = select(Note)
            for t in terms:
                stmt = stmt.where(Note.body.ilike(f"%{t}%"))
            for n in (await self.session.execute(scoped(stmt, Note).limit(limit))).scalars():
                snippet, ranges = plain_snippet(n.body, terms)
                hits.append(SearchHit("note", n.id, n.project_id, "", snippet, ranges,
                                      entity_id=n.entity_id, relationship_id=n.relationship_id, score=0.5))
        if "source" in kinds:
            fields_s = (Source.title, Source.url, Source.publisher, Source.notes)
            stmt = select(Source)
            for t in terms:
                stmt = stmt.where(or_(*(f.ilike(f"%{t}%") for f in fields_s)))
            for s in (await self.session.execute(scoped(stmt, Source).limit(limit))).scalars():
                snippet, ranges = plain_snippet(f"{s.title} {s.url} {s.publisher} {s.notes}", terms)
                hits.append(SearchHit("source", s.id, s.project_id, s.title or s.url, snippet, ranges, score=0.5))
        if "cluster" in kinds:
            stmt = select(Cluster)
            for t in terms:
                stmt = stmt.where(or_(Cluster.name.ilike(f"%{t}%"), Cluster.notes.ilike(f"%{t}%")))
            for c in (await self.session.execute(scoped(stmt, Cluster).limit(limit))).scalars():
                snippet, ranges = plain_snippet(f"{c.name} {c.notes}", terms)
                hits.append(SearchHit("cluster", c.id, c.project_id, c.name, snippet, ranges, score=1.5))
        hits.sort(key=lambda h: -h.score)
        return hits[:limit]

    async def _attach_context(self, hits: list[SearchHit], *, with_project_names: bool) -> None:
        """Note hits: relationship id + the attached entity's value as title. Project names when global."""
        note_ids = [h.id for h in hits if h.kind == "note"]
        if note_ids:
            notes = {
                n.id: n for n in (await self.session.execute(select(Note).where(Note.id.in_(note_ids)))).scalars()
            }
            entity_ids = [n.entity_id for n in notes.values() if n.entity_id]
            values = {}
            if entity_ids:
                rows = await self.session.execute(
                    select(Entity.id, Entity.value, Entity.type).where(Entity.id.in_(entity_ids))
                )
                values = {r[0]: (r[1], r[2]) for r in rows}
            for h in hits:
                note = notes.get(h.id)
                if h.kind != "note" or note is None:
                    continue
                h.relationship_id = note.relationship_id
                if note.entity_id and note.entity_id in values:
                    h.title = values[note.entity_id][0]
                    h.entity_type = _entity_type_value(values[note.entity_id][1])
                elif not h.title:
                    h.title = "Relationship note" if note.relationship_id else "Investigation note"
        if with_project_names and hits:
            pids = list({h.project_id for h in hits})
            names = dict((await self.session.execute(select(Project.id, Project.name).where(Project.id.in_(pids)))).all())
            for h in hits:
                h.project_name = names.get(h.project_id)


def _entity_type_value(raw: Any) -> str | None:
    """Entity types are stored by enum *name* (``EMAIL_ADDRESS``); expose the API value."""
    if raw is None:
        return None
    from ogi.models.entity import EntityType

    if isinstance(raw, EntityType):
        return raw.value
    try:
        return EntityType[str(raw)].value
    except KeyError:
        try:
            return EntityType(str(raw)).value
        except ValueError:
            return str(raw)


def _leaves(properties: dict[str, Any] | None) -> list[str]:
    from ogi.engine.resolution import iter_properties

    return [str(v) for _k, v in iter_properties(properties) if isinstance(v, (str, int, float)) and v != ""]
