from fastapi import APIRouter, Depends

from ogi.api import (
    agent,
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

api_router.include_router(_http_router)
# The WebSocket checks ?token= itself (browsers cannot set headers on WS).
api_router.include_router(websocket.router)
