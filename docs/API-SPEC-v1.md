# OGI Agent API v1 — contract (step 2)

Base URL: `/api/v1`. Auth: none by default; if `OGI_API_TOKEN` is set, send
`Authorization: Bearer <token>` (or `X-API-Token`). OpenAPI: `/docs`, `/openapi.json`.

An **investigation** is the agent-facing name of a project (same `projects` table).
A **relationship** is the agent-facing name of an edge (same `edges` table).
The legacy `/projects/{id}/...` routes used by the current UI stay unchanged and
also return the new fields.

## 1. Provenance fields (on entities AND relationships)

| Field | Type | Default | Meaning |
|---|---|---|---|
| `confidence` | `"confirmed" \| "probable" \| "plausible" \| "speculative"` | `"plausible"` | Analyst/agent certainty |
| `source_url` | string | `""` | Primary source URL |
| `accessed_at` | ISO datetime \| null | null | When the source was consulted |
| `source_ids` | UUID[] | `[]` | Linked `Source` records |
| `notes` | string | `""` | Short inline note (entities already had it; added to relationships) |

Rules:
- Creating/updating an entity or relationship with a non-empty `source_url`
  upserts a `Source` (unique per investigation + normalized URL) and adds its id
  to `source_ids`. `accessed_at` of the source = given `accessed_at` or now.
- Transform results get `confidence="probable"`, `accessed_at=now`, `source=<transform name>`.

## 2. Resources

### Investigation
`{id, name, description, created_at, updated_at, counts: {entities, relationships, notes, sources, events}}`

| Method | Path | Body / query | Response |
|---|---|---|---|
| POST | `/investigations` | `{name, description?}` | 201 Investigation |
| GET | `/investigations` | | Investigation[] |
| GET | `/investigations/{iid}` | | Investigation |
| PATCH | `/investigations/{iid}` | `{name?, description?}` | Investigation |
| DELETE | `/investigations/{iid}` | | 204 |
| GET | `/investigations/{iid}/summary` | `?format=json\|markdown` | Summary (JSON) or `text/markdown` |
| GET | `/investigations/{iid}/graph/export` | | Canonical document (§3) |

### Entities — `/investigations/{iid}/entities`
Entity = existing fields (`id, type, value, properties, icon, weight, notes, tags, source, origin_source, project_id, created_at, updated_at`) + provenance fields.

| Method | Path | Notes |
|---|---|---|
| GET | `` | filters: `type`, `confidence`, `q` (substring on value), `limit` (default 500, max 5000), `offset` |
| POST | `` | EntityCreate + provenance. 201 |
| GET/PATCH/DELETE | `/{id}` | PATCH accepts any field incl. provenance |
| POST | `/bulk` | §4 |

### Relationships — `/investigations/{iid}/relationships`
Relationship = `{id, source_id, target_id, label, weight, properties, bidirectional, source_transform, project_id, created_at}` + provenance.
GET (filters `entity_id` = either end, `label`, `confidence`, `limit`, `offset`), POST, GET/PATCH/DELETE `/{id}`.
Both ends must belong to the investigation (400 otherwise).

### Notes — `/investigations/{iid}/notes`
`Note {id, project_id, body (markdown), entity_id?, relationship_id?, author: "agent"|"human" (default "agent"), created_at, updated_at}`
GET (filters `entity_id`, `relationship_id`), POST, GET/PATCH/DELETE `/{id}`.
A note without entity/relationship is an investigation-level note.

### Sources — `/investigations/{iid}/sources`
`Source {id, project_id, url, title, publisher, accessed_at, notes, created_at, linked_entity_ids[], linked_relationship_ids[]}`
(`linked_*` are computed from `source_ids`.) GET, POST (409 if the normalized URL exists — return existing id in detail), GET/PATCH/DELETE `/{id}`.
Deleting a source removes its id from every `source_ids` list.

### Events — `/investigations/{iid}/events`
`InvestigationEvent {id, project_id, title, description, occurred_at, ends_at?, entity_ids[], lat?, lon?, location_label?, source_url, accessed_at?, confidence, notes, created_at, updated_at}`
GET (filters `since`, `until`, `entity_id`), POST, GET/PATCH/DELETE `/{id}`.
These events also appear in the existing derived feed `GET /projects/{id}/events`
(event_type `"investigation_event"`) so the timeline shows them.

## 3. Canonical JSON document (export format = bulk input format)

```json
{
  "format": "ogi-agent/v1",
  "exported_at": "2026-11-24T18:00:00Z",
  "investigation": {"id": "...", "name": "...", "description": "..."},
  "entities": [ { "id": "...", "type": "Domain", "value": "example.com", "...": "..." } ],
  "relationships": [ { "id": "...", "source_id": "...", "target_id": "...", "label": "resolves to" } ],
  "notes": [], "sources": [], "events": []
}
```

## 4. Bulk upsert — `POST /investigations/{iid}/entities/bulk`

```json
{
  "entities": [
    {"ref": "p1", "type": "Person", "value": "Jean Dupont", "confidence": "probable",
     "source_url": "https://example.org/article", "properties": {"city": "Lyon"}}
  ],
  "relationships": [
    {"source": "p1", "target": "uuid-or-ref", "label": "works_at", "confidence": "plausible"}
  ],
  "notes":   [{"entity": "p1", "body": "Found via press article"}],
  "sources": [{"url": "https://example.org/article", "title": "Press article"}],
  "events":  [{"title": "Joined company", "occurred_at": "2019-03-01", "entities": ["p1"]}],
  "merge": "fill"
}
```

- `ref` is a client-side handle; `source`/`target`/`entity`/`relationship`/`entities[]` accept a ref from this payload **or** an existing UUID (or an `id` from an export document, which acts as a ref).
- **Dedupe**: entities match an existing entity of the same investigation by `(type, normalized value)`; normalization = trim + collapse whitespace + casefold; `EmailAddress`/`Domain`/`Subdomain`/`URL` also strip a trailing dot/slash; `PhoneNumber` keeps digits and a leading `+`. Relationships match by `(source_id, target_id, label casefold)`.
- **merge** for matched items: `"fill"` (default) = add missing property keys, union tags, append notes if different, keep the **higher** confidence; `"overwrite"` = given fields replace existing ones; `"skip"` = leave existing untouched.
- **Atomic**: validated first, then written in one transaction. Any error → 422 `{error: {code: "BULK_VALIDATION_ERROR", details: [{kind, index, message}]}}` and nothing is written.
- Limits: 5000 entities, 10000 relationships per call.

Response 200:
```json
{"investigation_id": "...",
 "created": {"entities": 1, "relationships": 1, "notes": 1, "sources": 1, "events": 1},
 "updated": {"entities": 0, "relationships": 0},
 "refs": {"p1": "uuid"},
 "entity_ids": ["uuid"], "relationship_ids": ["uuid"]}
```

## 5. Summary — `GET /investigations/{iid}/summary`

```json
{
  "investigation": {"id": "...", "name": "...", "description": "..."},
  "counts": {"entities": 0, "relationships": 0, "notes": 0, "sources": 0, "events": 0},
  "entities_by_type": {"Domain": 3},
  "confidence": {"entities": {"confirmed": 0, "probable": 0, "plausible": 0, "speculative": 0},
                 "relationships": {"confirmed": 0, "probable": 0, "plausible": 0, "speculative": 0}},
  "hubs": [{"id": "...", "type": "...", "value": "...", "degree": 5}],
  "components": {"count": 2, "largest_size": 7, "isolated_entity_ids": []},
  "to_verify": [{"id": "...", "type": "...", "value": "...", "confidence": "speculative"}],
  "unsourced_entities": 4,
  "timeline": {"count": 0, "first": null, "last": null},
  "recent_entities": [{"id": "...", "type": "...", "value": "...", "created_at": "..."}],
  "digest": "markdown, <= 4000 chars, for an LLM context window"
}
```
`hubs` = top 10 by degree; `to_verify` = up to 20 speculative/plausible entities, speculative first; `recent_entities` = last 10.
`?format=markdown` returns only the `digest` as `text/markdown`.
