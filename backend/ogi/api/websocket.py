"""WebSocket endpoint for real-time transform / agent job notifications.

Clients connect per project to ``/api/v1/ws/transforms/{project_id}`` and
receive ``TransformJobMessage`` / ``AgentEventMessage`` JSON as jobs progress.
Each connection subscribes to the in-process :mod:`ogi.events` bus; a small
forwarding task drains the subscription queue into the socket.

If ``OGI_API_TOKEN`` is set the client must pass it as ``?token=...``
(browsers cannot set headers on WebSocket handshakes).
"""

from __future__ import annotations

import asyncio
import json
import logging
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect

from ogi.api.security import token_matches
from ogi.events import EventBus, event_bus

logger = logging.getLogger("ogi.ws")

router = APIRouter(prefix="/ws", tags=["websocket"])


class ConnectionManager:
    """Track active WebSocket connections grouped by project."""

    def __init__(self, bus: EventBus | None = None) -> None:
        self._bus = bus or event_bus
        self._connections: dict[UUID, list[WebSocket]] = {}

    async def connect(self, project_id: UUID, ws: WebSocket) -> None:
        await ws.accept()
        self._connections.setdefault(project_id, []).append(ws)
        logger.info("WS connected for project %s (total: %d)", project_id, len(self._connections[project_id]))

    def disconnect(self, project_id: UUID, ws: WebSocket) -> None:
        conns = self._connections.get(project_id)
        if conns and ws in conns:
            conns.remove(ws)
            if not conns:
                del self._connections[project_id]

    async def forward_events(self, project_id: UUID, ws: WebSocket) -> None:
        """Pump bus messages for ``project_id`` into ``ws`` until cancelled or the socket dies."""
        queue = self._bus.subscribe(project_id)
        try:
            while True:
                message = await queue.get()
                await ws.send_text(message)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("WS forwarder for project %s stopped", project_id, exc_info=True)
        finally:
            self._bus.unsubscribe(project_id, queue)

    async def broadcast_to_project(self, project_id: UUID, message: str) -> None:
        """Send a JSON string to all connections for a project, cleaning up dead ones."""
        conns = self._connections.get(project_id)
        if not conns:
            return
        dead: list[WebSocket] = []
        for ws in list(conns):
            try:
                await ws.send_text(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(project_id, ws)


ws_manager = ConnectionManager()


async def _project_exists(project_id: UUID) -> bool:
    from ogi.db import database as db_module
    from ogi.store.project_store import ProjectStore

    if db_module.async_session_maker is None:
        return False
    async with db_module.async_session_maker() as session:
        return await ProjectStore(session).get(project_id) is not None


@router.websocket("/transforms/{project_id}")
async def ws_transforms(
    ws: WebSocket,
    project_id: UUID,
    token: str | None = Query(default=None),
) -> None:
    """WebSocket endpoint for transform job events on a project."""

    # Optional OGI_API_TOKEN check (no-op when unset); constant-time compare.
    if not token_matches(token):
        await ws.close(code=4001, reason="Unauthorized")
        return

    if not await _project_exists(project_id):
        await ws.close(code=4004, reason="Project not found")
        return

    await ws_manager.connect(project_id, ws)
    forwarder = asyncio.create_task(ws_manager.forward_events(project_id, ws))
    # Let the forwarder subscribe before we start serving the socket.
    await asyncio.sleep(0)

    try:
        while True:
            text = await ws.receive_text()
            try:
                msg = json.loads(text)
            except json.JSONDecodeError:
                continue

            msg_type = msg.get("type")

            if msg_type == "ping":
                await ws.send_text(json.dumps({"type": "pong"}))

            elif msg_type == "cancel":
                job_id = msg.get("job_id")
                if job_id:
                    await _handle_cancel(project_id, job_id)

    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("WebSocket error for project %s", project_id)
    finally:
        forwarder.cancel()
        try:
            await forwarder
        except (asyncio.CancelledError, Exception):
            pass
        ws_manager.disconnect(project_id, ws)


async def _handle_cancel(project_id: UUID, job_id: str) -> None:
    """Cancel a transform job requested over the socket (idempotent)."""
    from ogi.api.transforms import cancel_run
    from ogi.db import database as db_module
    from ogi.store.transform_run_store import TransformRunStore

    try:
        run_id = UUID(job_id)
    except ValueError:
        logger.warning("Received invalid cancel job id: %s", job_id)
        return

    if db_module.async_session_maker is None:
        return
    try:
        async with db_module.async_session_maker() as session:
            run_store = TransformRunStore(session)
            run = await run_store.get(run_id)
            if run is None or run.project_id != project_id:
                return
            try:
                await cancel_run(run_id, run_store)
            except HTTPException:
                pass  # already finished / cancelled
    except Exception:
        logger.exception("Failed to cancel run %s", job_id)
