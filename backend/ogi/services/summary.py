"""Investigation summary + markdown digest for LLM context windows (API spec §5)."""
from __future__ import annotations

from collections import Counter
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from ogi.engine import analysis
from ogi.engine.graph_engine import GraphEngine
from ogi.models.cluster import Cluster
from ogi.models.edge import Edge
from ogi.models.entity import Entity
from ogi.models.investigation import (
    ComponentsSummary,
    ConfidenceHistogram,
    ConfidenceSummary,
    HubItem,
    InvestigationRef,
    InvestigationSummary,
    RecentEntity,
    SummaryCounts,
    TimelineSpan,
    ToVerifyItem,
)
from ogi.models.investigation_event import InvestigationEvent
from ogi.models.note import Note
from ogi.models.project import Project
from ogi.models.provenance import Confidence, as_confidence, confidence_rank, utc
from ogi.models.source import Source

DIGEST_MAX_CHARS = 4000
HUBS_LIMIT = 10
TO_VERIFY_LIMIT = 20
RECENT_LIMIT = 10


def _histogram(values: list[Confidence | str]) -> ConfidenceHistogram:
    counter = Counter(as_confidence(v).value for v in values)
    return ConfidenceHistogram(**{c.value: counter.get(c.value, 0) for c in Confidence})


def _short(value: str, limit: int = 80) -> str:
    value = " ".join((value or "").split())
    return value if len(value) <= limit else value[: limit - 1] + "…"


async def build_summary(session: AsyncSession, project: Project) -> InvestigationSummary:
    pid: UUID = project.id
    entities = list(
        (await session.execute(select(Entity).where(Entity.project_id == pid).order_by(Entity.created_at)))
        .scalars()
        .all()
    )
    edges = list((await session.execute(select(Edge).where(Edge.project_id == pid))).scalars().all())
    notes = list((await session.execute(select(Note).where(Note.project_id == pid))).scalars().all())
    source_count = len((await session.execute(select(Source.id).where(Source.project_id == pid))).all())
    cluster_count = len((await session.execute(select(Cluster.id).where(Cluster.project_id == pid))).all())
    events = list(
        (await session.execute(select(InvestigationEvent).where(InvestigationEvent.project_id == pid)))
        .scalars()
        .all()
    )

    # Graph metrics reuse the in-memory engine + analysis helpers (fresh, not the shared cache).
    graph = GraphEngine()
    for entity in entities:
        graph.add_entity(entity)
    for edge in edges:
        try:
            graph.add_edge(edge)
        except ValueError:
            continue
    degree = {eid: len(graph._adjacency.get(eid, set())) for eid in graph.entities}
    by_id = {e.id: e for e in entities}

    hubs = [
        HubItem(id=eid, type=by_id[eid].type.value, value=by_id[eid].value, degree=deg)
        for eid, deg in sorted(degree.items(), key=lambda kv: (-kv[1], by_id[kv[0]].value))
        if deg > 0
    ][:HUBS_LIMIT]

    components = analysis.connected_components(graph)
    isolated = [e.id for e in entities if degree.get(e.id, 0) == 0]
    components_summary = ComponentsSummary(
        count=len(components),
        largest_size=max((len(c) for c in components), default=0),
        isolated_entity_ids=isolated,
    )

    weak = [e for e in entities if as_confidence(e.confidence) in (Confidence.SPECULATIVE, Confidence.PLAUSIBLE)]
    weak.sort(key=lambda e: (confidence_rank(e.confidence), -degree.get(e.id, 0)))
    to_verify = [
        ToVerifyItem(id=e.id, type=e.type.value, value=e.value, confidence=as_confidence(e.confidence))
        for e in weak[:TO_VERIFY_LIMIT]
    ]

    unsourced = sum(1 for e in entities if not (e.source_url or "").strip() and not (e.source_ids or []))

    moments = [utc(ev.occurred_at) for ev in events if ev.occurred_at is not None]
    timeline = TimelineSpan(
        count=len(events),
        first=min(moments) if moments else None,
        last=max(moments) if moments else None,
    )

    recent_sorted = sorted(entities, key=lambda e: utc(e.created_at) or utc(e.updated_at), reverse=True)
    recent = [
        RecentEntity(id=e.id, type=e.type.value, value=e.value, created_at=e.created_at)
        for e in recent_sorted[:RECENT_LIMIT]
    ]

    summary = InvestigationSummary(
        investigation=InvestigationRef(id=pid, name=project.name, description=project.description),
        counts=SummaryCounts(
            entities=len(entities),
            relationships=len(edges),
            notes=len(notes),
            sources=source_count,
            events=len(events),
            clusters=cluster_count,
        ),
        entities_by_type=dict(sorted(Counter(e.type.value for e in entities).items(), key=lambda kv: -kv[1])),
        confidence=ConfidenceSummary(
            entities=_histogram([e.confidence for e in entities]),
            relationships=_histogram([e.confidence for e in edges]),
        ),
        hubs=hubs,
        components=components_summary,
        to_verify=to_verify,
        unsourced_entities=unsourced,
        timeline=timeline,
        recent_entities=recent,
    )
    summary.digest = render_digest(summary, notes=notes, events=events)
    return summary


def render_digest(
    summary: InvestigationSummary,
    *,
    notes: list[Note] | None = None,
    events: list[InvestigationEvent] | None = None,
    max_chars: int = DIGEST_MAX_CHARS,
) -> str:
    """Compact markdown digest, hard-capped at ``max_chars`` characters."""
    inv = summary.investigation
    c = summary.counts
    lines: list[str] = [f"# {_short(inv.name, 120)}"]
    if inv.description:
        lines += ["", _short(inv.description, 400)]
    lines += [
        "",
        f"**{c.entities} entities**, {c.relationships} relationships, {c.notes} notes, "
        f"{c.sources} sources, {c.events} events, {c.clusters} clusters.",
    ]
    if summary.entities_by_type:
        lines.append("Types: " + ", ".join(f"{t} {n}" for t, n in summary.entities_by_type.items()))
    ce = summary.confidence.entities
    cr = summary.confidence.relationships
    lines.append(
        f"Confidence (entities): confirmed {ce.confirmed}, probable {ce.probable}, "
        f"plausible {ce.plausible}, speculative {ce.speculative}."
    )
    lines.append(
        f"Confidence (relationships): confirmed {cr.confirmed}, probable {cr.probable}, "
        f"plausible {cr.plausible}, speculative {cr.speculative}."
    )
    comp = summary.components
    lines.append(
        f"Graph: {comp.count} connected component(s), largest {comp.largest_size}, "
        f"{len(comp.isolated_entity_ids)} isolated; {summary.unsourced_entities} unsourced entities."
    )
    if summary.timeline.count:
        first = summary.timeline.first.date().isoformat() if summary.timeline.first else "?"
        last = summary.timeline.last.date().isoformat() if summary.timeline.last else "?"
        lines.append(f"Timeline: {summary.timeline.count} event(s) from {first} to {last}.")

    if summary.hubs:
        lines += ["", "## Hubs"]
        lines += [f"- {h.type} `{_short(h.value)}` — degree {h.degree}" for h in summary.hubs]
    if summary.to_verify:
        lines += ["", "## To verify"]
        lines += [f"- [{t.confidence.value}] {t.type} `{_short(t.value)}`" for t in summary.to_verify]
    if events:
        ordered = sorted(events, key=lambda ev: utc(ev.occurred_at))  # type: ignore[arg-type, return-value]
        lines += ["", "## Key events"]
        lines += [
            f"- {utc(ev.occurred_at).date().isoformat()} — {_short(ev.title)}"  # type: ignore[union-attr]
            for ev in ordered[-10:]
        ]
    if notes:
        recent_notes = sorted(notes, key=lambda n: utc(n.created_at), reverse=True)[:5]  # type: ignore[arg-type, return-value]
        lines += ["", "## Recent notes"]
        lines += [f"- {_short(n.body, 160)}" for n in recent_notes]
    if summary.recent_entities:
        lines += ["", "## Recent entities"]
        lines += [f"- {r.type} `{_short(r.value)}`" for r in summary.recent_entities]

    out: list[str] = []
    size = 0
    marker = "\n…(truncated)"
    for line in lines:
        extra = len(line) + (1 if out else 0)
        if size + extra > max_chars - len(marker):
            out.append(marker.strip())
            break
        out.append(line)
        size += extra
    return "\n".join(out)[:max_chars]
