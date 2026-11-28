# Step 5 contract — AI Investigator pipeline + agent panel

Source of truth for the step 5 work (PLAN.md › À CONSERVER 4, À AJOUTER 6, Rendu par vue ›
Panneau agent). Extends `API-SPEC-v1.md`.

## 1. Pipeline

One run = one explicit pipeline with three phases. The free ReAct loop (think → tool → think …,
loop detection, replans) is gone.

| Phase (`run.phase`) | Step row (`agent_steps.type`) | What happens |
|---|---|---|
| `plan` | `plan` (1) | **One LLM call.** Input: goal, entities in scope as `id \| type \| value \| runnable transforms`, project memory, retry context. Output: ordered items. Each item is validated and stored on `run.plan`. |
| `execute` | `tool_call` (+ `tool_result`) per item | Items run **in order**: `pending → running → done / failed / skipped`. Tools flagged `requires_approval` (`run_transform`, `create_entity`) pause the run first (`waiting_approval`). Entities/edges an item creates are appended to `run.discoveries`. |
| `synthesis` | `summary` (1) | **One LLM call.** Input: goal, executed plan (status + summaries/errors), discoveries. Output: `run.summary`. Run → `completed`, phase → `done`. |

Rules:

- **Plan validation.** Allowed tools: `run_transform` (needs a `transform_name` that can run on
  the entity, and an entity in scope given by id or exact value) and `create_entity` (needs
  `params.type` + `params.value`). Invalid, out-of-scope or duplicate items are **kept** with
  status `skipped` and `error: "Invalid plan item: …"`, so the analyst can see what the model
  proposed. At most `min(OGI_AGENT_MAX_PLAN_ITEMS=8, budget.max_transforms)` executable items.
- **Failure of one item** (transform error, API error) → item `failed` with `error`; the run goes on.
- **Failure of an LLM call** (plan or synthesis) → run `failed` with `error`. Discoveries that
  were already made are kept; `summary` gets a short fallback ("N of M plan items completed; K
  new entities discovered.").
- **Budgets** (`max_steps`, `max_transforms`, `max_runtime_sec`, defaults unchanged) never kill
  a run halfway: remaining items become `skipped` (error = which budget) and the run goes
  straight to synthesis. Time spent waiting for an approval is recorded in `usage.paused_sec`
  and does not count against `max_runtime_sec`.
- **Approvals.** `approve` runs the item; `approve` with `approve_all: true` also sets
  `config.auto_approve` so later items run without prompts. `reject` marks the item `skipped`
  ("Rejected by the analyst[: note]") and the run **continues** with the next item.
  `POST /start` with `auto_approve: true` never asks.
- **Cancel** closes every open step (status `rejected`), marks open items `skipped`, phase `done`.
- **Retry** creates a new run with the same goal, scope, provider and budget; the planner gets
  the previous run's summary/error and the items it already executed.
- **Discoveries** are rows that did not exist before the item ran. They are found by taking a
  snapshot of the investigation's entity and edge ids before the tool runs. Transforms upsert,
  so re-finding an existing entity is not a discovery.
- Providers are unchanged: OpenAI (Responses API), Anthropic, Gemini (OpenAI-compatible
  endpoint), Ollama (OpenAI-compatible, keyless, `OGI_OLLAMA_BASE_URL`). All of them implement a
  single `complete_json(instruction, messages)`; `plan()` / `synthesize()` are shared.
  `ScriptedLLMProvider([LlmPlan, LlmSynthesis | Exception, …])` replays responses for tests.
- Steps are claimed one at a time by the in-process worker (unchanged claim / stale-recovery
  logic), so a backend restart resumes the run where it stopped.

## 2. Storage

`agent_runs` gains three columns (Alembic `0004_agent_pipeline`, guarded: existing columns are
skipped; SQLite files are upgraded at startup, new ones use `create_all`):

| Column | Type | Default |
|---|---|---|
| `phase` | VARCHAR(16) enum `plan\|execute\|synthesis\|done` | `plan` |
| `plan` | JSON list of plan items | `[]` |
| `discoveries` | JSON list of discoveries | `[]` |

Step type `plan` is new. The old `think` / `approval_request` / `error` values stay in the enum
only so old rows still load; if the worker meets one, it fails that run cleanly.

## 3. API (`/api/v1/projects/{project_id}/agent`)

Endpoints are unchanged; run responses now use `AgentRunRead`.

| Method | Path | Body | Response |
|---|---|---|---|
| POST | `/start` | `{prompt, scope: {mode: "all"\|"selected", entity_ids}, budget?, provider?, model?, auto_approve?: false}` | 201 `AgentRunRead` |
| GET | `/runs?statuses=a,b&limit=` | | `AgentRunRead[]` (newest first) |
| GET | `/runs/{run_id}` | | `AgentRunRead` |
| GET | `/runs/{run_id}/steps` | | `AgentStep[]` (audit trail) |
| POST | `/runs/{run_id}/cancel` | | `AgentRunRead` |
| POST | `/runs/{run_id}/retry` | | 201 `AgentRunRead` |
| POST | `/runs/{run_id}/steps/{step_id}/approve` | `{note?, approve_all?: false}` | `AgentStep` |
| POST | `/runs/{run_id}/steps/{step_id}/reject` | `{note?}` | `AgentStep` |
| GET/PUT | `/settings`, `/settings/models`, `/settings/test` | unchanged | |

`step_id` for approve/reject = `plan_item.step_id` of the item in `waiting_approval`.

```jsonc
// AgentRunRead
{
  "id": "uuid", "project_id": "uuid", "user_id": "uuid",
  "status": "pending|running|paused|completed|failed|cancelled",
  "phase": "plan|execute|synthesis|done",
  "prompt": "Map the relatives of Jean Martin",
  "scope": {"mode": "all", "entity_ids": []},
  "provider": "ollama", "model": "llama3.1",
  "config": {"provider_service": "", "auto_approve": false, "resume_context": {…}?},
  "budget": {"max_steps": 50, "max_transforms": 20, "max_runtime_sec": 600},
  "usage": {"steps_used": 3, "transforms_run": 1, "llm_calls": 2, "prompt_tokens": 35, "completion_tokens": 18},
  "summary": "…" | null, "error": "…" | null,
  "plan": [AgentPlanItem…], "discoveries": [AgentDiscovery…],
  "created_at": "…", "updated_at": "…", "completed_at": "…" | null
}

// AgentPlanItem
{
  "id": "uuid", "index": 0, "title": "Domain of analyst@example.com",
  "tool_name": "run_transform|create_entity",
  "tool_params": {"entity_id": "uuid", "transform_name": "email_to_domain"},
  "transform_name": "email_to_domain" | null,
  "entity_id": "uuid" | null, "entity_value": "analyst@example.com" | null,
  "status": "pending|running|waiting_approval|done|failed|skipped",
  "step_id": "uuid" | null,             // the tool_call step running this item
  "summary": "Ran transform …" | null,  // tool summary when done
  "error": "…" | null,                  // failure / skip / rejection reason
  "discovery_count": 1,                 // new entities produced by this item
  "started_at": "…" | null, "completed_at": "…" | null
}

// AgentDiscovery
{
  "kind": "entity|edge", "id": "uuid",
  "plan_item_id": "uuid", "plan_item_index": 0, "produced_by": "email_to_domain|create_entity",
  "entity_type": "Domain", "value": "example.com",        // entity only
  "source_id": "uuid", "target_id": "uuid", "label": "…", // edge only
  "confidence": "probable", "created_at": "…"
}
```

Events on the in-process bus (`/ws/transforms/{project_id}` channel): `agent_run_started`,
`agent_plan_ready`, `agent_item_started`, `agent_item_completed`, `agent_item_failed`,
`agent_budget_exceeded`, `agent_approval_requested`, `agent_approval_resolved`,
`agent_run_completed`, `agent_run_failed`, `agent_run_cancelled`.

## 4. Agent panel (right column, `InvestigatorPanel`)

Top bar: one-line status (`aria-live="polite"`: "Planning…", "Running step 2 of 4…", "Waiting
for your approval.", "Finished: 3 of 4 steps done, 5 new entities.") + icon actions with
tooltips: **Stop** (active run), **Run again** / **New run** (finished run), **Settings**
(provider / model / API key dialog, always there).

No run shown → **empty state**: one sentence ("Give the agent a goal.") + one action: the goal
form (textarea, scope toggle *Whole investigation / Selection (n)*, checkbox "Ask before each
step that changes the graph" (on by default), **Start**, ⌘/Ctrl+Enter).

Run shown → vertical list of steps:

1. Goal text + **phase stepper** `Plan → Running → Done` (ordered list, `aria-current="step"`,
   check mark when complete, red ✕ + "stopped" where a failed/cancelled run stopped).
2. **Plan**: skeleton while planning, then one row per item: status icon **and** text label
   (Pending / Running (spinner, stops under reduced motion) / Needs approval / Done / Failed /
   Skipped), number, title, mono `transform · entity`, summary or error. An item waiting for
   approval shows inline **Run step**, **Run all**, **Skip**. Counter `finished/total`.
3. **Discoveries**: one card per new entity, rendered as a `<button>`: type icon, mono value, type ·
   step n · producer, confidence badge (text + colour dot), chevron; "+ N new relationships".
   Activating a card → `centerView = "graph"`, the entity is selected (`selectNodes`), the Sigma
   camera is centred on it (`centerCameraOnNode`, ratio ≤ 0.8); the graph is reloaded first if
   the entity is newer than the loaded graph.
4. **Synthesis**: skeleton while it is written, then the summary text.
5. Run error in a red bordered `role="alert"` box.

Live progress: the panel polls `GET /runs/{id}` every 1.5 s while the run is active (agent
events are not streamed to the UI yet) and reloads the graph when the discovery count grows.
Colour only for meaning (status green/red/amber, confidence); everything else uses greys.
Every control is a native button/input with a visible focus ring.
