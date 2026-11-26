# Step 4 contract — clusters + views

Source of truth for the step 4 backend and frontend work. Extends `API-SPEC-v1.md`.

## 1. Clusters (new)

A **cluster** is a named, coloured group of entities inside one investigation
("Famille Dupont", "Entreprise X"). An entity can belong to **at most one** cluster
(simple mental model, simple canvas rendering).

### Model — table `clusters`

| Field | Type | Default | Notes |
|---|---|---|---|
| `id` | UUID | uuid4 | |
| `project_id` | UUID FK `projects.id` ON DELETE CASCADE | | indexed |
| `name` | str (1..120) | | unique per investigation (case-insensitive) → 409 on clash |
| `color` | str | `"#8E8E93"` | `#RRGGBB`; validated by regex, stored upper-case |
| `collapsed` | bool | `false` | UI state: cluster shown as one node on the canvas |
| `entity_ids` | UUID[] (JSON) | `[]` | members; order = insertion order; no duplicates |
| `notes` | str | `""` | |
| `created_at`, `updated_at` | datetime (UTC) | now | |

Membership rule: adding an entity to cluster B removes it from any other cluster of the
same investigation (in the same transaction). Deleting an entity removes its id from
every cluster (store-level cleanup on entity delete, like `source_ids` for sources).
Entity ids must belong to the investigation → 400 otherwise.

Alembic migration `0003_clusters` (guarded like 0002: skip if the table exists).

### Endpoints — `/api/v1/investigations/{iid}/clusters`

| Method | Path | Body | Response |
|---|---|---|---|
| GET | `` | | `Cluster[]` (oldest first) |
| POST | `` | `{name, color?, entity_ids?, collapsed?, notes?}` | 201 `Cluster` |
| GET | `/{cid}` | | `Cluster` |
| PATCH | `/{cid}` | any of `name, color, collapsed, notes, entity_ids` (`entity_ids` replaces the list) | `Cluster` |
| DELETE | `/{cid}` | | 204 (entities are kept) |
| POST | `/{cid}/members` | `{entity_ids: UUID[]}` | `Cluster` (adds, moving from other clusters) |
| DELETE | `/{cid}/members` | `{entity_ids: UUID[]}` | `Cluster` (removes; unknown ids ignored) |

The same router is also mounted for the UI under `/api/v1/projects/{pid}/clusters`
(same handlers, the UI uses `/projects/...` everywhere else).

Export / bulk: `GET /graph/export` gains `"clusters": [...]`; bulk accepts
`"clusters": [{"name", "color"?, "entities": [ref-or-uuid, ...]}]` — matched by name
(case-insensitive), members merged. Summary gains `counts.clusters`.

## 2. Frontend data (already in types)

- `Entity` and `Edge` carry `confidence: "confirmed" | "probable" | "plausible" | "speculative"`,
  `source_url`, `accessed_at`, `source_ids` (backend already returns them).
- `Cluster` type mirrors the model above (`types/cluster.ts`).
- `api.clusters.{list,create,update,delete,addMembers,removeMembers}(projectId, ...)`.

## 3. View rendering rules (PLAN.md › Rendu par vue)

**Graph (Sigma)**
- Node: dark grey disc `#1F1F22`, 1.5px border `#3A3A3C`, monochrome light icon `#F5F5F7`.
  Entity-type colours are no longer used for fill (colour = meaning only).
- Selected node: thick white border (3px `#F5F5F7`). Hover: border `#8E8E93`.
- Confidence: node border colour = confidence colour (confirmed green, probable blue,
  plausible amber, speculative grey + dashed ring if feasible). Always doubled by a text
  label in the inspector (Badge) — never colour alone.
- Edges: mid grey `#48484A`, 1px; labels **on hover only** (edge hovered, or edges of the
  hovered/selected node). Speculative edges dashed if the program allows it, else lighter.
- Strong links (step 6) = thicker line — keep a `strong` edge attribute hook.
- Clusters: very light coloured halo behind member nodes (convex hull / blurred circles,
  alpha ≈ 0.10) + cluster name label. Collapsed cluster = a single node (cluster colour
  border, name, member count); edges to members are re-routed to it.
- Fit to view leaves room for the bottom dock (padding-bottom ≈ 80px).

**Map (MapLibre)**: default basemap CARTO Dark Matter (no key needed for the public
style `https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json`), white markers,
grey cluster circles with white count, MapLibre controls restyled dark, OSM/CARTO
attribution kept. Toolbar → floating dock.

**Timeline**: thin axis, one dot per event (entities' `created_at` + investigation
events), brush to select a time window → graph below filtered to that window
(`api.graph.window`). Floating dock: interval, play, reset.

**Tree (new view)**: Person entities linked by `parent_of`, `child_of`, `married_to`,
`spouse_of`, `sibling_of` (labels compared case-insensitively, `_`/space equivalent;
`works_at`/`member_of` shown as an org chip on the card). Generations aligned
(top → bottom), orthogonal 1px lines, compact Person cards (name, birth–death dates from
properties `birth_date`/`death_date` if present, optional photo `visual_image_url`).
Pure layout function in `lib/familyTree.ts` (unit-tested). Rendered with SVG/HTML
(pan + zoom), click on a card selects the entity (inspector). Empty state when no family
relations.

**Clusters UI**: left sidebar list (colour dot, name, count, collapse toggle, menu
rename/recolour/delete); "Group selection" action in dock + ⌘K + node context menu;
"Add to cluster ▸" in context menu.

**Context menu**: shadcn `ContextMenu`-styled (dark popover), no `window.confirm`
(use the shared delete confirmation from `uiStore.requestDelete`).
