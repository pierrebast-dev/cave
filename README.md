# Cave

**A visual brain for an OSINT AI agent, also usable by a human analyst.**

Cave stores what an investigation finds (people, organisations, domains, emails,
places, events) as a graph. Every fact carries a source, an access date and a
confidence level. An AI agent writes into Cave through a REST API, in one call
if it wants. A human reads and edits the same graph in a calm, dark interface
with four views: Graph, Map, Timeline and family Tree.

![Graph view](docs/screenshots/readme/1-graph.png)

> **Forked from [khashashin/ogi](https://github.com/khashashin/ogi)** (OpenGraph Intel),
> commit `cd95b4a`. Licensed under the **GNU AGPL v3**, like the original. See
> [LICENSE](LICENSE), [NOTICE](NOTICE) and [LEGAL.md](LEGAL.md). Cave is not
> affiliated with or endorsed by the upstream authors.

---

## Contents

- [Features](#features)
- [Quick start](#quick-start)
- [Architecture](#architecture)
- [API guide for AI agents](#api-guide-for-ai-agents)
- [Interface](#interface)
- [Configuration](#configuration)
- [Development and tests](#development-and-tests)
- [Privacy and security](#privacy-and-security)
- [What changed from upstream](#what-changed-from-upstream)
- [Contributing](#contributing)
- [License](#license)

---

## Features

- **API-first.** Full REST API with OpenAPI docs at `/docs`. Bulk import of a whole
  finding (entities, relationships, notes, sources, events) in **one atomic call**,
  with deduplication. One-call graph export and an LLM-ready Markdown summary.
- **Provenance on everything.** Each entity and relationship has `source_url`,
  `accessed_at`, `confidence` (`confirmed` / `probable` / `plausible` / `speculative`)
  and notes.
- **Find matches (entity resolution).** Finds likely duplicates and strong links:
  same email, same phone (normalised to E.164), same name and city, shared property
  values. Each pair gets a score and the reasons behind it. Merge or ignore it in one
  click. Strong links are drawn thicker on the graph.
- **Global full-text search.** `Ctrl+K` / `⌘K` searches entity values, property
  values and notes (SQLite FTS5, ignores accents, prefix match, highlighted snippets).
- **Four views.** Graph (Sigma.js, force-directed and hierarchical layouts), Map
  (MapLibre on CARTO Dark Matter), Timeline (brush to select a time window) and
  Tree (genealogy from `parent_of` / `married_to`).
- **Clusters.** Named, coloured groups of entities ("Famille Dupont", "Company X"),
  drawn as halos on the graph, collapsible into one node.
- **AI Investigator.** One clear pipeline: plan → run transforms → write a synthesis.
  Each step that changes the graph can wait for your approval. Works with OpenAI,
  Anthropic, Gemini or a local **Ollama**.
- **26 built-in transforms** (DNS, WHOIS, certificates, IP/ASN, geolocation, web/IOC
  extraction, email, hash, username, location).
- **Zero infrastructure.** Two Docker containers, SQLite by default. No Redis, no
  Supabase, no login. PostgreSQL is optional.

## Quick start

Requirements: Docker with Compose.

```bash
git clone <this repo> cave && cd cave
docker compose up -d --build
```

| What | URL |
|---|---|
| Interface | http://127.0.0.1:3000 |
| API | http://127.0.0.1:8000/api/v1 |
| OpenAPI docs (interactive) | http://127.0.0.1:8000/docs |
| Health check | http://127.0.0.1:8000/health |

Both ports are bound to `127.0.0.1` only, because there is no login.
Copy `.env.example` to `.env` to change settings (see [Configuration](#configuration)).

To try it, create an investigation in the left sidebar, or send the
[bulk example](#3-send-findings-in-one-call) below.

## Architecture

```
┌──────────────────────────┐        ┌───────────────────────────────────────────┐
│ frontend (nginx :3000)   │  /api  │ backend (FastAPI :8000)                   │
│ React 19 + Vite + TS     │ ─────▶ │  REST API v1 (/api/v1, OpenAPI at /docs)  │
│ Tailwind v4 + shadcn/ui  │        │  in-process job runner (transforms, agent)│
│ Sigma.js · MapLibre      │        │  entity resolution · FTS5 search          │
│ Zustand stores           │        │  SQLModel + Alembic                       │
└──────────────────────────┘        └──────────────┬────────────────────────────┘
                                                   │
┌──────────────────┐   HTTP (/api/v1)              ▼
│ your AI agent    │ ───────────────▶   SQLite (volume ogi_data)
└──────────────────┘                    or PostgreSQL (--profile postgres)
```

| Folder | Content |
|---|---|
| `backend/ogi/api/` | REST routers: investigations, entities, relationships, notes, sources, events, clusters, resolution, search, agent, transforms |
| `backend/ogi/engine/` | Graph engine, analysis, transform runner, `resolution.py` (match scoring) |
| `backend/ogi/agent/` | AI Investigator pipeline and LLM providers |
| `backend/ogi/store/` | Data access, including `search_store.py` (FTS5 index) |
| `backend/ogi/transforms/` | The 26 built-in transforms |
| `frontend/src/components/` | Shell (header, sidebar, panels, ⌘K), views, dialogs |
| `frontend/src/stores/` | Zustand state (graph, clusters, agent, resolution, UI) |
| `docs/` | API contracts (`API-SPEC-v1.md`, `STEP4-SPEC.md` to `STEP6-SPEC.md`) and screenshots |

Vocabulary: an **investigation** is the agent-facing name of a project, and a
**relationship** is the agent-facing name of an edge. The UI uses `/projects/{id}/…`
routes; agents should use `/investigations/{id}/…`. Both read the same data.

## API guide for AI agents

Base URL: `http://127.0.0.1:8000/api/v1`. All bodies are JSON.
If `OGI_API_TOKEN` is set, send `Authorization: Bearer <token>` (or `X-API-Token: <token>`).
Errors use one envelope: `{"error": {"code": "...", "message": "...", "details": ...}}`.

### Recommended agent loop

1. `POST /investigations`: create a workspace (once).
2. `GET /investigations/{id}/summary?format=markdown`: read the current state into
   your context (at most 4000 characters).
3. Research, then `POST /investigations/{id}/entities/bulk`: write everything you
   found in one call (deduplicated, atomic).
4. `GET /investigations/{id}/resolution/matches`: check for duplicates and links you
   did not notice, then merge or dismiss them.
5. `GET /investigations/{id}/search?q=...`: look things up before you create them.
6. Repeat from step 2.

### Endpoints

| Area | Method and path | Purpose |
|---|---|---|
| Investigations | `POST /investigations` · `GET /investigations` · `GET/PATCH/DELETE /investigations/{id}` | Workspaces |
| Context | `GET /investigations/{id}/summary` (`?format=json\|markdown`) | Counts, hubs, entities to verify, timeline, LLM digest |
| Export | `GET /investigations/{id}/graph/export` | Full canonical document (same format as bulk input) |
| Entities | `GET/POST /investigations/{id}/entities` · `GET/PATCH/DELETE …/entities/{eid}` | Filters: `type`, `confidence`, `q`, `limit`, `offset` |
| Bulk | `POST /investigations/{id}/entities/bulk` | Upsert entities, relationships, notes, sources, events in one transaction |
| Relationships | `GET/POST /investigations/{id}/relationships` · `GET/PATCH/DELETE …/{rid}` | Filters: `entity_id`, `label`, `confidence` |
| Notes | `GET/POST /investigations/{id}/notes` · `…/{nid}` | Markdown notes on an entity, a relationship or the investigation |
| Sources | `GET/POST /investigations/{id}/sources` · `…/{sid}` | One record per normalised URL |
| Events | `GET/POST /investigations/{id}/events` · `…/{evid}` | Dated events (Timeline view), optional coordinates |
| Clusters | `GET/POST /investigations/{id}/clusters` · `…/{cid}` · `POST/DELETE …/{cid}/members` | Named, coloured groups |
| Matches | `GET /investigations/{id}/resolution/matches` | Scored duplicate / link pairs with reasons |
| Merge | `POST /investigations/{id}/resolution/merge` | Fold duplicates into one entity |
| Dismiss | `POST/DELETE /investigations/{id}/resolution/dismissals` | Hide a pair / show all again |
| Search | `GET /investigations/{id}/search?q=` · `GET /search?q=` | Full-text search in one / all investigations |
| Agent | `POST /projects/{id}/agent/start` · `GET …/agent/runs/{run}` · `POST …/runs/{run}/steps/{step}/approve` | Built-in AI Investigator |
| Transforms | `GET /transforms` · `GET /transforms/for-entity/{eid}` · `POST /transforms/{name}/run` · `GET /transforms/runs/{run}` | Run one of the 26 transforms on an entity |

Entity types: `Person`, `Organization`, `EmailAddress`, `PhoneNumber`, `Username`,
`SocialMedia`, `Location`, `Domain`, `Subdomain`, `URL`, `IPAddress`, `ASNumber`,
`Network`, `MXRecord`, `NSRecord`, `Nameserver`, `SSLCertificate`, `HTTPHeader`,
`Hash`, `Document`, `Vulnerability`.

Full contracts: [docs/API-SPEC-v1.md](docs/API-SPEC-v1.md) (core API, bulk, summary),
[docs/STEP4-SPEC.md](docs/STEP4-SPEC.md) (clusters, views),
[docs/STEP5-SPEC.md](docs/STEP5-SPEC.md) (agent pipeline),
[docs/STEP6-SPEC.md](docs/STEP6-SPEC.md) (matches, search).

### Request examples

The responses below are shortened (`…`). Real ids are UUIDs.

#### 1. Create an investigation

```bash
curl -s -X POST http://127.0.0.1:8000/api/v1/investigations \
  -H 'Content-Type: application/json' \
  -d '{"name": "Famille Dupont", "description": "Relatives and companies of Jean Dupont"}'
```

```json
{"id": "6f1c…", "name": "Famille Dupont", "description": "Relatives and companies of Jean Dupont",
 "counts": {"entities": 0, "relationships": 0, "notes": 0, "sources": 0, "events": 0}}
```

#### 2. Read the state into your context

```bash
curl -s "http://127.0.0.1:8000/api/v1/investigations/$IID/summary?format=markdown"
```

```markdown
# Famille Dupont

**4 entities**, 3 relationships, 1 notes, 1 sources, 1 events, 0 clusters.
Types: Person 2, Organization 1, EmailAddress 1
…
## To verify
- [plausible] Person `Marie Dupont`
```

#### 3. Send findings in one call

`ref` is your own handle inside the payload. `source` / `target` / `entity` accept a
ref or an existing UUID. Entities are deduplicated by `(type, normalised value)`.
With `"merge": "fill"`, existing entities get the missing properties and the higher
confidence. The call is atomic: if one item is invalid, you get a 422 with the list
of problems and nothing is written.

```bash
curl -s -X POST "http://127.0.0.1:8000/api/v1/investigations/$IID/entities/bulk" \
  -H 'Content-Type: application/json' -d @finding.json
```

`finding.json`:

```json
{
  "entities": [
    {"ref": "jean", "type": "Person", "value": "Jean Dupont", "confidence": "confirmed",
     "source_url": "https://example.org/annuaire/jean-dupont",
     "properties": {"city": "Lyon", "birth_date": "1961-04-12", "email": "jean.dupont@example.fr"}},
    {"ref": "marie", "type": "Person", "value": "Marie Dupont", "confidence": "plausible"},
    {"ref": "org", "type": "Organization", "value": "Atelier Rhône", "confidence": "probable",
     "properties": {"city": "Lyon", "website": "atelier-rhone.fr"}},
    {"ref": "mail", "type": "EmailAddress", "value": "jean.dupont@example.fr", "confidence": "probable"}
  ],
  "relationships": [
    {"source": "jean", "target": "marie", "label": "married_to", "confidence": "probable"},
    {"source": "jean", "target": "org", "label": "works_at", "confidence": "probable",
     "source_url": "https://example.org/annuaire/jean-dupont"},
    {"source": "jean", "target": "mail", "label": "uses"}
  ],
  "notes": [{"entity": "jean", "body": "Listed as manager in the 2019 company register."}],
  "sources": [{"url": "https://example.org/annuaire/jean-dupont", "title": "Business directory"}],
  "events": [{"title": "Atelier Rhône founded", "occurred_at": "1998-06-01", "entities": ["org"]}],
  "merge": "fill"
}
```

Response:

```json
{"investigation_id": "6f1c…",
 "created": {"entities": 4, "relationships": 3, "notes": 1, "sources": 1, "events": 1},
 "updated": {"entities": 0, "relationships": 0},
 "refs": {"jean": "a1…", "marie": "b2…", "org": "c3…", "mail": "d4…"},
 "entity_ids": ["a1…", "b2…", "c3…", "d4…"], "relationship_ids": ["…", "…", "…"]}
```

Sending the same payload again creates nothing new (`created` is all zeros). An existing
item is only counted in `updated` when the payload actually changes it.

#### 4. Find duplicates and strong links

```bash
curl -s "http://127.0.0.1:8000/api/v1/investigations/$IID/resolution/matches?min_score=0.5"
```

```json
{
  "matches": [{
    "pair_key": "a1…:e5…",
    "entity_ids": ["a1…", "e5…"],
    "entities": [{"id": "a1…", "type": "Person", "value": "Jean Dupont"},
                 {"id": "e5…", "type": "Person", "value": "DUPONT Jean"}],
    "score": 0.9978, "strong": true, "kind": "duplicate", "connected": false,
    "reasons": [
      {"code": "same_email", "label": "Same email", "detail": "jean.dupont@example.fr", "weight": 0.9},
      {"code": "same_phone", "label": "Same phone", "detail": "+33612345678", "weight": 0.85},
      {"code": "name_city", "label": "Same name and city", "detail": "…", "weight": 0.85}
    ]
  }],
  "total": 1, "entity_count": 5, "strong_threshold": 0.8, "dismissed_count": 0
}
```

`score = 1 − Π(1 − weight)` over the reasons. `strong` means `score ≥ 0.8`. `kind` is
`duplicate` when both entities have the same type and share an identity reason (same
value, email, phone, name and city, or name); otherwise it is `link`.

#### 5. Merge a duplicate, or dismiss a pair

```bash
# Keep a1…, fold e5… into it: relationships, notes, events and cluster membership move, e5… is deleted.
curl -s -X POST "http://127.0.0.1:8000/api/v1/investigations/$IID/resolution/merge" \
  -H 'Content-Type: application/json' -d '{"keep_id": "a1…", "merge_ids": ["e5…"]}'

# Not the same person: hide the pair from later scans (idempotent).
curl -s -X POST "http://127.0.0.1:8000/api/v1/investigations/$IID/resolution/dismissals" \
  -H 'Content-Type: application/json' -d '{"entity_ids": ["a1…", "e5…"]}'
```

Merge response:

```json
{"entity": {"id": "a1…", "value": "Jean Dupont",
            "properties": {"email": "jean.dupont@example.fr", "city": "Lyon",
                           "phone": "06 12 34 56 78", "aliases": ["DUPONT Jean"]}},
 "merged_ids": ["e5…"], "relationships_moved": 1, "relationships_removed": [], "notes_moved": 0}
```

A merge cannot be undone.

#### 6. Search before you create

```bash
curl -s "http://127.0.0.1:8000/api/v1/investigations/$IID/search?q=zephyr&kinds=entity,note"
```

```json
{"query": "zephyr", "engine": "fts5",
 "hits": [{"kind": "note", "id": "…", "title": "Jean Dupont",
           "snippet": "Rencontre au café Zéphyr, quai Saint-Antoine…",
           "highlights": [[18, 24]], "entity_id": "a1…", "entity_type": "Person", "score": 2.31}]}
```

Every word must match, as a prefix. Accents and case are ignored. `highlights` are
`[start, end)` character ranges in `snippet`. `GET /search?q=` searches all investigations.

#### 7. Export everything

```bash
curl -s "http://127.0.0.1:8000/api/v1/investigations/$IID/graph/export" > famille-dupont.json
```

The export (`"format": "ogi-agent/v1"`) can be sent back to `…/entities/bulk` of another
investigation to copy it.

## Interface

Dark, monochrome, Apple-style. Colour is only used for meaning: confidence
(green = confirmed, blue = probable, amber = plausible, grey dashed = speculative,
always with a text label), cluster colours and errors.

| Area | Content |
|---|---|
| Header | Investigation name, view switch (Graph / Map / Timeline / Tree), search (⌘K), agent panel |
| Left sidebar | Investigations, clusters, entity types (filter), entity palette |
| Centre | The active view, with a small floating dock of view tools at the bottom |
| Right panel | Entity inspector (properties, sources, confidence, notes) or the agent panel |

Keyboard: `⌘K` / `Ctrl+K` search and actions, `1`–`4` switch views, `Esc` closes
panels, `Del` deletes the selection (with confirmation), `?` lists all shortcuts.

| Map | Timeline |
|---|---|
| ![Map](docs/screenshots/readme/2-map.png) | ![Timeline](docs/screenshots/readme/3-timeline.png) |
| **Tree** | **Agent panel** |
| ![Tree](docs/screenshots/readme/4-tree.png) | ![Agent panel](docs/screenshots/readme/5-agent-panel.png) |
| **Find matches** | **⌘K full-text search** |
| ![Find matches](docs/screenshots/step6/step6-find-matches.png) | ![Search](docs/screenshots/step6/step6-search-note.png) |

## Configuration

Settings come from environment variables (prefix `OGI_`), read from `.env` at the
repository root. All are optional. See [.env.example](.env.example) for the full list.

| Variable | Default | Meaning |
|---|---|---|
| `OGI_API_TOKEN` | empty | When set, every API call needs `Authorization: Bearer <token>` |
| `OGI_ALLOWED_HOSTS` | `localhost,127.0.0.1,[::1],backend` | Host headers the API accepts. Blocks DNS rebinding. Add your hostname behind a reverse proxy |
| `OGI_PORT` / `OGI_FRONTEND_PORT` | `8000` / `3000` | Host ports (bound to 127.0.0.1) |
| `OGI_USE_SQLITE` | `true` | `false` = use PostgreSQL (`OGI_DATABASE_URL`) |
| `OGI_LLM_PROVIDER` / `OGI_LLM_MODEL` | empty | Default AI Investigator provider (`openai`, `anthropic`, `gemini`, `ollama`) and model. Can also be set in the agent panel settings |
| `OGI_OLLAMA_BASE_URL` | `http://localhost:11434/v1` | Local Ollama endpoint (from Docker, use `http://host.docker.internal:11434/v1`) |
| `OGI_AGENT_MAX_PLAN_ITEMS` | `8` | Maximum steps in one agent plan |

LLM and transform API keys are entered in the UI (⌘K → "API keys"). They are stored
encrypted in the database with a key generated on first start.

### Optional PostgreSQL

```bash
# in .env: OGI_USE_SQLITE=false and OGI_RUN_DB_MIGRATIONS=true
docker compose --profile postgres up -d --build
```

With PostgreSQL, search uses `ILIKE` instead of FTS5 (same API, `"engine": "like"`).

### Data and backups

With Docker, the SQLite database, media files and the auto-generated
`.ogi_secret_key` (it encrypts the stored API keys) live in the `ogi_data` volume.
Back up the key together with the database.

## Development and tests

```bash
# Backend (Python 3.14, uv): run from backend/
cd backend
uv sync --extra dev
uv run uvicorn ogi.main:app --reload     # http://127.0.0.1:8000
uv run pytest -q
uv run ruff check ogi tests

# Frontend (Node, pnpm): run from frontend/
cd frontend
pnpm install
pnpm dev                                 # http://localhost:5173, proxies /api to :8000
pnpm exec tsc -b && pnpm lint && pnpm test --run
```

Database schema: SQLite creates it at startup. Alembic migrations
(`backend/alembic/versions/`) are used for PostgreSQL and to upgrade older SQLite files.

## Privacy and security

- **No telemetry and no analytics.** Both were removed from the upstream code.
- Network calls only happen when you run a transform (it contacts the public service
  it queries, for example crt.sh, ip-api.com or Nominatim), when the AI Investigator
  calls your LLM provider, and when the map loads tiles from CARTO / OpenStreetMap.
- There is no login. Keep the ports on `127.0.0.1`, or set `OGI_API_TOKEN` before you
  expose the API. See [SECURITY.md](SECURITY.md) for the full security model and how
  to report a vulnerability.
- **Use it lawfully.** You are responsible for the data you collect and for respecting
  the terms of the services that transforms query, and data-protection law (GDPR).
  Read [LEGAL.md](LEGAL.md).

## What changed from upstream

| Removed | Added |
|---|---|
| Login, Supabase, sharing/members | Agent API: investigations, bulk upsert, export, summary |
| Redis/RQ and separate workers (now in-process) | Provenance and confidence on entities and relationships, notes, sources, events |
| CLI, Transform Hub, plugin system | Clusters, Timeline brush, family Tree view |
| Billing, telemetry, Google Analytics | One-pipeline AI Investigator with an agent panel |
| Landing pages, light theme | Find matches (entity resolution + merge), FTS5 search in ⌘K |
| | New UI: shadcn/ui, dark monochrome theme, 3-column layout |

All 26 upstream transforms, the graph analysis, the map and import/export are kept.

## Contributing

Issues and pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) first.

## Credits

Cave is built on [OGI — OpenGraph Intel](https://github.com/khashashin/ogi) by
khashashin and contributors. The transforms, graph engine, analysis, map and
import/export come from that project. Thank you.

## License

GNU Affero General Public License v3.0. Cave is a fork of
[khashashin/ogi](https://github.com/khashashin/ogi); see [LICENSE](LICENSE) and
[LEGAL.md](LEGAL.md). If you run a modified version as a network service, the AGPL
requires you to offer its source code to the users of that service.
