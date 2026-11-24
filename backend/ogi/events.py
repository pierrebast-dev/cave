"""In-process publish/subscribe event bus.

Replaces the former Redis pub/sub channel ``ogi:transform_events:<project_id>``.
Everything runs in one process and one event loop, so a plain dict of
per-project subscriber queues is enough:

* ``publish(project_id, message_json)`` is synchronous and non-blocking; it can
  be called from any coroutine (job runner, agent orchestrator, API routes).
* ``subscribe(project_id)`` returns an ``asyncio.Queue`` that receives every
  message published for that project until ``unsubscribe`` is called.

Queues are bounded; when a slow consumer's queue is full the oldest message is
dropped instead of blocking publishers (a stuck WebSocket must never stall a
transform).
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from uuid import UUID

logger = logging.getLogger("ogi.events")

Subscriber = asyncio.Queue[str]


class EventBus:
    def __init__(self, max_queue_size: int = 1000) -> None:
        self._max_queue_size = max_queue_size
        self._queues: dict[UUID, set[Subscriber]] = {}
        self._callbacks: dict[UUID, set[Callable[[str], None]]] = {}

    def subscribe(self, project_id: UUID) -> Subscriber:
        queue: Subscriber = asyncio.Queue(maxsize=self._max_queue_size)
        self._queues.setdefault(project_id, set()).add(queue)
        return queue

    def unsubscribe(self, project_id: UUID, queue: Subscriber) -> None:
        subscribers = self._queues.get(project_id)
        if not subscribers:
            return
        subscribers.discard(queue)
        if not subscribers:
            self._queues.pop(project_id, None)

    def add_callback(self, project_id: UUID, callback: Callable[[str], None]) -> None:
        self._callbacks.setdefault(project_id, set()).add(callback)

    def remove_callback(self, project_id: UUID, callback: Callable[[str], None]) -> None:
        callbacks = self._callbacks.get(project_id)
        if callbacks:
            callbacks.discard(callback)
            if not callbacks:
                self._callbacks.pop(project_id, None)

    def subscriber_count(self, project_id: UUID) -> int:
        return len(self._queues.get(project_id, ())) + len(self._callbacks.get(project_id, ()))

    def publish(self, project_id: UUID | str, message: str) -> None:
        """Deliver ``message`` (a JSON string) to every subscriber of the project."""
        pid = project_id if isinstance(project_id, UUID) else UUID(str(project_id))
        for queue in list(self._queues.get(pid, ())):
            if queue.full():
                # Drop the oldest message rather than block the publisher.
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            queue.put_nowait(message)
        for callback in list(self._callbacks.get(pid, ())):
            try:
                callback(message)
            except Exception:
                logger.exception("Event bus callback failed for project %s", pid)


event_bus = EventBus()


def publish(project_id: UUID | str, message: str) -> None:
    event_bus.publish(project_id, message)
