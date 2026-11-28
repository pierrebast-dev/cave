# Step 6 contract — entity resolution ("Find matches") + global full-text search

Source of truth for the step 6 work (PLAN.md › À AJOUTER 2 and 5, Rendu par vue › Graphe
"liens forts = trait plus épais"). Extends `API-SPEC-v1.md`. Every route exists under
`/api/v1/investigations/{id}/…` (documented in OpenAPI) and under `/api/v1/projects/{id}/…`
(same handlers, used by the UI, hidden from the schema).

## 1. Entity resolution

### 1.1 Algorithm (`backend/ogi/engine/resolution.py`, pure functions, no DB)

Blocking + evidence combination, so there is no O(n²) scan:

1. For every entity, extract normalized **keys**:
   - emails: lower-case, trimmed (from the value of `EmailAddress` entities and from any
     property that looks like an email);
   - phones: best-effort **E.164** without extra dependencies (`06 12 34 56 78`,
     `+33 (0)6 12 34 56 78` and `0033 6 12 34 56 78` give the same key; national numbers use
     the default region `FR`; fewer than 6 digits = ignored);
   - name key: accents removed, lower-case, tokens sorted (`DUPONT Jean` = `Jean Dupont`);
   - cities (`city`, `town`, `ville`, `locality`, `location`, …);
   - identifier-like property values (`username`, `website`, `iban`, `siret`, …) and other
     shared property values;
   - the entity value itself.
2. Entities that share a key are a **candidate pair**. A key shared by more than
   `MAX_BLOCK = 8` entities is noise and skipped.
3. Each shared key is one **reason** with a weight:

   | code | label (UI) | weight |
   |---|---|---|
   | `same_value` | Same value | 0.95 |
   | `same_email` | Same email | 0.90 |
   | `same_phone` | Same phone | 0.85 |
   | `name_city` | Same name and city | 0.85 |
   | `value_in_property` | Value used as a property | 0.60 |
   | `same_name` | Same name | 0.55 |
   | `email_domain` | Email on this domain | 0.45 |
   | `shared_property` | Shared property value | 0.35 (identifier) / 0.20 (value) / 0.15 (date) |

4. `score = 1 − Π(1 − weight)` over the pair's reasons (independent evidence).
5. `strong = score ≥ 0.8` (`STRONG_THRESHOLD`).
6. `kind = "duplicate"` when both entities have the **same type** and at least one reason is an
   identity reason (`same_value`, `same_email`, `same_phone`, `name_city`, `same_name`);
   otherwise `kind = "link"` (two different things sharing an attribute).
7. `connected = true` when an edge already links the two entities.
8. Pairs below `min_score` (default 0.3) and dismissed pairs are dropped. Sorted by score.

### 1.2 Endpoints

| Method | Path | Body / query | Response |
|---|---|---|---|
| GET | `…/resolution/matches` | `min_score` (0..1, default 0.3), `kind` (`duplicate`\|`link`), `include_dismissed`, `limit` (≤ 2000) | `MatchList` |
| POST | `…/resolution/dismissals` | `{"entity_ids": [a, b]}` | 204, idempotent |
| DELETE | `…/resolution/dismissals` | — | 204 (forget every ignored pair) |
| POST | `…/resolution/merge` | `{"keep_id": a, "merge_ids": [b, …]}` (1–50) | `MergeResponse` |

```json
// GET /api/v1/investigations/{id}/resolution/matches
{
  "matches": [{
    "pair_key": "<smaller uuid>:<larger uuid>",
    "entity_ids": ["…", "…"],
    "entities": [{"id": "…", "type": "Person", "value": "Jean Dupont"},
                 {"id": "…", "type": "Person", "value": "DUPONT Jean"}],
    "score": 0.9978, "strong": true, "kind": "duplicate", "connected": false,
    "reasons": [{"code": "same_email", "label": "Same email", "detail": "jean.dupont@example.fr", "weight": 0.9}]
  }],
  "total": 1, "entity_count": 7, "strong_threshold": 0.8, "dismissed_count": 0
}
```

Errors (standard envelope `{"error": {"code", "message"}}`): 400 when an id does not belong
to the investigation, when the two dismissed ids are equal, or when `merge_ids` only contains
`keep_id`. Nothing is written on error.

Dismissals are stored in `resolution_dismissals` (`project_id`, `pair_key`, unique together;
Alembic migration `0005_resolution`, cascade on project delete).

### 1.3 Merge rules (`backend/ogi/services/merge.py`, one transaction, not undoable)

- **Fields:** properties are completed (`keep` wins on conflicts); a different duplicate value
  is kept in `properties.aliases`; tags and `source_ids` are unioned; notes appended; the higher
  confidence is kept; an empty `source_url` is filled.
- **Relationships** are re-pointed to `keep`. A relationship that would become a self-loop is
  deleted. One that would duplicate an existing edge (same endpoints and label,
  case-insensitive) is deleted after its notes/sources move to the survivor.
- **Notes**, **event links** and **cluster membership** move to `keep` (`keep` inherits the
  duplicate's cluster only when it has none).
- Dismissed pairs that mention a merged entity are removed.
- The in-memory graph cache is updated (`sync_graph`).

## 2. Full-text search

### 2.1 Index (`backend/ogi/store/search_store.py`)

- **SQLite (default):** table `search_docs` (kind, item_id, project_id, entity_id, entity_type,
  title, body) + FTS5 table `search_fts` (external content, `tokenize='unicode61
  remove_diacritics 2'`, so the search ignores accents and case).
- Kept in sync by **SQL triggers** on `entities`, `notes`, `sources` and `clusters`, so every
  write path (REST, bulk import, merge, agent, transforms, undo) is indexed with no app code.
- Indexed text: entity value (title) + property values, tags, entity notes field (body); note
  body; source title/url/publisher/notes; cluster name/notes.
- Created at startup when missing and **rebuilt when stale** (row counts differ) by
  `ensure_search_index()`. The index is not part of the Alembic schema.
- **PostgreSQL / SQLite without FTS5:** fallback `ILIKE` on the same fields (`engine: "like"`).

### 2.2 Query

- Every word must match, as a prefix (`jean dup` → `"jean"* AND "dup"*`). FTS syntax characters
  are dropped; at most 8 words.
- Ranking: `bm25` with the title weighted ×10; entities first on ties.
- Snippets: FTS5 `snippet()` (12 tokens). Highlights are returned as `[start, end)` ranges in
  the plain snippet, never as HTML.

| Method | Path | Query | Response |
|---|---|---|---|
| GET | `/investigations/{id}/search` | `q` (1–200 chars, required), `kinds` (comma list of `entity,note,source,cluster`), `limit` (≤ 100, default 20) | `SearchResponse` |
| GET | `/search` | same, across every investigation (hits carry `project_name`) | `SearchResponse` |

```json
{
  "query": "zephyr", "engine": "fts5",
  "hits": [{
    "kind": "note", "id": "…", "project_id": "…", "project_name": null,
    "title": "Jean Dupont", "snippet": "Rencontre au café Zéphyr, quai Saint-Antoine…",
    "highlights": [[17, 23]], "entity_id": "…", "entity_type": "Person",
    "relationship_id": null, "score": 2.31
  }]
}
```

Note hits use the attached entity's value as `title` (or "Relationship note" /
"Investigation note").

## 3. UI

- **Find matches dialog** (`components/shell/MatchesDialog.tsx`), opened from the graph dock
  (scan icon with the match count) and from ⌘K ("Find matches"). One card per pair: both
  entities, score in %, a `Strong` badge, `Duplicate` or `Shared attribute`, the reasons, and
  "Already linked on the graph" when connected. Actions: **Focus** (selects both entities and
  centres the graph), **Ignore** (dismissal), **Merge** (duplicates only, keeps the first
  entity, asks for confirmation, then reloads the graph and clusters). Ignored pairs can be
  shown again.
- **Strong links:** matches are loaded with the investigation (`stores/resolutionStore.ts`).
  An edge whose two ends are a strong match is drawn with `STRONG_EDGE_WIDTH` (3.5 px vs 1 px).
  The colour stays grey: thickness is the meaning, as PLAN.md asks.
- **⌘K search** (`components/shell/CommandPalette.tsx` + `hooks/useBackendSearch.ts`): free text
  is sent to the backend after a 150 ms debounce (older requests are aborted). Results come in
  two groups, Entities and Notes, with the snippet and the matched words in bold. Choosing a
  hit selects the entity, opens the inspector and centres the graph. Queries that use the filter
  syntax (`type:`, `tag:`, `source:`) and failed requests fall back to the in-memory entity
  match.

## 4. Tests

- Backend: `tests/test_resolution.py` (normalisation, scoring, kinds, dismissals, merge of
  fields/edges/notes/clusters/events, errors) and `tests/test_search.py` (FTS sync on every
  write path, accents, prefix match, highlights, global search, startup rebuild, LIKE
  fallback).
- Frontend: `lib/resolution.test.ts`, `components/shell/MatchesDialog.test.tsx`,
  `hooks/useBackendSearch.test.tsx`.

## 5. Known limits

- Merge keeps the first entity of the pair; there is no "choose which one to keep" yet.
- Merge cannot be undone (the graph undo stack does not cover it).
- Phone normalisation is best effort (default region FR), not a full `phonenumbers` parse.
- The PostgreSQL path (ILIKE fallback, migration 0005) is covered by unit tests only, not run
  against a real PostgreSQL server.
