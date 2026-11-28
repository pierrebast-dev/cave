"""Prompt builders for the two LLM calls of the AI Investigator pipeline.

The pipeline (docs/STEP5-SPEC.md) makes exactly two kinds of LLM calls:

* **plan**: goal + scope entities (with ids and the transforms each can run) +
  project memory -> a short ordered list of plan items;
* **synthesis**: goal + executed plan + discoveries -> the final summary.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from ogi.agent.models import AgentRun
from ogi.agent.project_memory_store import AgentProjectMemoryStore
from ogi.store.entity_store import EntityStore

# Returns the transform names runnable on an entity (injected: keeps this module engine-free).
TransformLister = Callable[[Any], list[str]]

PLATFORM_KEYWORDS = (
    "youtube",
    "github",
    "reddit",
    "twitter",
    "x.com",
    "instagram",
    "tiktok",
    "linkedin",
    "facebook",
    "telegram",
    "discord",
    "twitch",
)


@dataclass
class AgentContextBuilder:
    max_scope_entities: int = 40
    max_transforms_per_entity: int = 25
    max_discoveries_in_synthesis: int = 60
    transform_lister: TransformLister | None = None

    # ------------------------------------------------------------------ plan
    async def build_plan_messages(
        self,
        *,
        run: AgentRun,
        session: AsyncSession,
        max_items: int,
    ) -> list[dict[str, str]]:
        entity_store = EntityStore(session)
        scope_summary = await self._build_scope_summary(run, entity_store)
        project_memory = await AgentProjectMemoryStore(session).build_read_model(run.project_id)

        messages: list[dict[str, str]] = [
            {
                "role": "user",
                "content": (
                    f"Investigation goal:\n{run.prompt}\n\n"
                    f"Entities in scope (id | type | value | runnable transforms):\n{scope_summary}\n\n"
                    f"Return at most {max_items} plan items."
                ),
            },
            {"role": "system", "content": self._render_goal_focus(run.prompt)},
        ]
        if project_memory.summary or project_memory.known_facts or project_memory.recent_runs:
            messages.append({"role": "system", "content": self._render_project_memory(project_memory)})
        resume_context = self._render_resume_context(run)
        if resume_context:
            messages.append({"role": "system", "content": resume_context})
        return messages

    # ------------------------------------------------------------- synthesis
    def build_synthesis_messages(self, *, run: AgentRun) -> list[dict[str, str]]:
        plan_lines = []
        for item in run.plan or []:
            line = f"{int(item.get('index', 0)) + 1}. [{item.get('status')}] {item.get('title')}"
            if item.get("summary"):
                line += f" -> {str(item['summary'])[:300]}"
            if item.get("error"):
                line += f" (error: {str(item['error'])[:200]})"
            plan_lines.append(line)

        discoveries = [d for d in (run.discoveries or []) if d.get("kind") == "entity"]
        discovery_lines = [
            f"- {d.get('entity_type')}: {d.get('value')} (confidence {d.get('confidence') or 'unknown'})"
            for d in discoveries[: self.max_discoveries_in_synthesis]
        ]
        if len(discoveries) > self.max_discoveries_in_synthesis:
            discovery_lines.append(f"- ... and {len(discoveries) - self.max_discoveries_in_synthesis} more")
        edge_count = sum(1 for d in (run.discoveries or []) if d.get("kind") == "edge")
        plan_text = "\n".join(plan_lines) or "- (empty plan)"
        discovery_text = "\n".join(discovery_lines) or "- none"

        return [
            {
                "role": "user",
                "content": (
                    f"Investigation goal:\n{run.prompt}\n\n"
                    f"Executed plan:\n{plan_text}\n\n"
                    f"New entities discovered ({len(discoveries)}), new relationships: {edge_count}\n"
                    f"{discovery_text}"
                ),
            }
        ]

    # --------------------------------------------------------------- helpers
    @staticmethod
    def _render_project_memory(project_memory: object) -> str:
        summary = getattr(project_memory, "summary", "") or ""
        known_facts = getattr(project_memory, "known_facts", []) or []
        recent_findings = getattr(project_memory, "recent_findings", []) or []
        recent_runs = getattr(project_memory, "recent_runs", []) or []

        sections: list[str] = ["Project memory from prior AI Investigator activity:"]
        if summary:
            sections.append(f"Summary:\n{summary}")
        if known_facts:
            sections.append("Known facts:\n" + "\n".join(f"- {item}" for item in known_facts[-6:]))
        if recent_findings:
            sections.append("Recent findings:\n" + "\n".join(f"- {item}" for item in recent_findings[-6:]))
        if recent_runs:
            rendered_runs = []
            for item in recent_runs[-4:]:
                prompt = getattr(item, "prompt", "")
                status = getattr(item, "status", "")
                run_summary = getattr(item, "summary", "")
                rendered_runs.append(f"- [{status}] {prompt}: {run_summary}")
            sections.append("Recent runs:\n" + "\n".join(rendered_runs))
        sections.append("Do not plan transforms that prior runs already ran on the same entity.")
        return "\n\n".join(sections)

    @staticmethod
    def _render_goal_focus(prompt: str) -> str:
        normalized = prompt.lower()
        targets = [keyword for keyword in PLATFORM_KEYWORDS if keyword in normalized]
        if not targets:
            return (
                "Stay tightly aligned to the user goal. Prefer direct enrichment of the requested target over "
                "broad lateral pivots. A short plan that answers the goal beats a long exploratory one."
            )
        rendered_targets = ", ".join(sorted(set(targets)))
        return (
            f"Goal focus: the user explicitly asked about {rendered_targets}. "
            "Prioritize entities and transforms directly related to that target and do not pivot into "
            "unrelated accounts."
        )

    @staticmethod
    def _render_resume_context(run: AgentRun) -> str:
        if not isinstance(run.config, dict):
            return ""
        resume = run.config.get("resume_context")
        if not isinstance(resume, dict):
            return ""

        lines = [
            "Resume context from a previous investigator run:",
            f"- source run id: {resume.get('source_run_id') or 'unknown'}",
            f"- source status: {resume.get('source_status') or 'unknown'}",
        ]
        if resume.get("source_summary"):
            lines.append(f"- prior summary: {resume['source_summary']}")
        if resume.get("source_error"):
            lines.append(f"- prior error: {resume['source_error']}")
        attempted = resume.get("attempted_actions") if isinstance(resume.get("attempted_actions"), list) else []
        if attempted:
            lines.append("Previously attempted actions to avoid repeating:")
            lines.extend(f"- {item}" for item in attempted[-10:])
        lines.append("Continue from these results; do not restart from scratch or repeat the same actions.")
        return "\n".join(lines)

    async def _build_scope_summary(self, run: AgentRun, entity_store: EntityStore) -> str:
        if (run.scope or {}).get("mode") == "selected":
            entities = []
            for value in (run.scope.get("entity_ids") or [])[: self.max_scope_entities]:
                entity = await entity_store.get(UUID(str(value)))
                if entity is not None and entity.project_id == run.project_id:
                    entities.append(entity)
        else:
            entities = await entity_store.list_by_project(run.project_id, limit=self.max_scope_entities)
        if not entities:
            return "- none (the investigation is empty: plan create_entity items only if the goal names one)"
        lines = [self._render_entity(entity) for entity in entities]
        if len(entities) >= self.max_scope_entities:
            lines.append("- ... (more entities exist; only the first ones are listed)")
        return "\n".join(lines)

    def _render_entity(self, entity: Any) -> str:
        transforms: list[str] = []
        if self.transform_lister is not None:
            transforms = self.transform_lister(entity)[: self.max_transforms_per_entity]
        type_value = entity.type.value if hasattr(entity.type, "value") else str(entity.type)
        return f"- {entity.id} | {type_value} | {entity.value} | {', '.join(transforms) or 'no transforms'}"
