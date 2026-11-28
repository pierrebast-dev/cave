from fastapi import APIRouter, Depends

from ogi.api import (
    agent,
    agent_entities,
    clusters,
    investigation_events,
    investigations,
    notes,
    relationships,
    resolution,
    search,
    sources,
    api_keys,
    edges,
    entities,
    events,
    export,
    graph,
    import_,
    locations,
    map,
    projects,
    settings,
    timeline,
    transforms,
    websocket,
)
from ogi.api.security import require_api_token

api_router = APIRouter(prefix="/api/v1")

# Every HTTP route is guarded by the optional OGI_API_TOKEN check (no-op when unset).
_http_router = APIRouter(dependencies=[Depends(require_api_token)])
_http_router.include_router(projects.router)
_http_router.include_router(entities.router)
_http_router.include_router(edges.router)
_http_router.include_router(transforms.router)
_http_router.include_router(graph.router)
_http_router.include_router(export.router)
_http_router.include_router(import_.router)
_http_router.include_router(api_keys.router)
_http_router.include_router(settings.router)
_http_router.include_router(events.router)
_http_router.include_router(timeline.router)
_http_router.include_router(map.router)
_http_router.include_router(locations.router)
_http_router.include_router(agent.router)
# Agent-facing API (docs/API-SPEC-v1.md): investigations = projects, relationships = edges.
_http_router.include_router(investigations.router)
_http_router.include_router(agent_entities.router)
_http_router.include_router(relationships.router)
_http_router.include_router(notes.router)
_http_router.include_router(sources.router)
_http_router.include_router(investigation_events.router)
# Step 4: clusters, same handlers under both prefixes (docs/STEP4-SPEC.md §1).
_http_router.include_router(clusters.router)
_http_router.include_router(clusters.projects_router)
# Step 6: entity resolution + full-text search (docs/STEP6-SPEC.md).
_http_router.include_router(resolution.router)
_http_router.include_router(resolution.projects_router)
_http_router.include_router(search.router)
_http_router.include_router(search.projects_router)
_http_router.include_router(search.global_router)

api_router.include_router(_http_router)
# The WebSocket checks ?token= itself (browsers cannot set headers on WS).
api_router.include_router(websocket.router)
