"""Local in-process async event bus implementing MessageBrokerPort with idempotency and DLQ."""

from __future__ import annotations

import fnmatch
import logging
from collections import deque
from typing import Any

from packages.contracts.events import EventEnvelope
from packages.core.ports import EventHandler, MessageBrokerPort

logger = logging.getLogger("orchestra.event_bus")


class LocalAsyncEventBus(MessageBrokerPort):
    """Production-compatible port implementation for single-host Windows dev & tests."""

    def __init__(self, *, max_seen_ids: int = 10000, max_dlq_size: int = 1000) -> None:
        self._subscribers: list[tuple[str, EventHandler]] = []
        self._seen_keys: deque[str] = deque(maxlen=max_seen_ids)
        self._seen_set: set[str] = set()
        self.dead_letter_queue: deque[dict[str, Any]] = deque(maxlen=max_dlq_size)
        self.history: deque[EventEnvelope] = deque(maxlen=1000)

    def _mark_seen(self, key: str) -> bool:
        if key in self._seen_set:
            return False
        if len(self._seen_keys) == self._seen_keys.maxlen:
            evicted = self._seen_keys.popleft()
            self._seen_set.discard(evicted)
        self._seen_keys.append(key)
        self._seen_set.add(key)
        return True

    async def subscribe(self, pattern: str, handler: EventHandler) -> None:
        self._subscribers.append((pattern, handler))

    async def publish(self, event: EventEnvelope) -> None:
        dedup_key = event.idempotency_key or event.event_id
        if not self._mark_seen(dedup_key):
            logger.debug("Dropped duplicate event idempotency_key=%s", dedup_key)
            return
        self.history.append(event)
        for pattern, handler in list(self._subscribers):
            if fnmatch.fnmatchcase(event.event_type, pattern):
                try:
                    await handler(event)
                except Exception as exc:
                    logger.exception("Event handler failed for %s: %s", event.event_type, exc)
                    self.dead_letter_queue.append(
                        {
                            "event": event.model_dump(mode="json"),
                            "handler": getattr(handler, "__qualname__", str(handler)),
                            "error": str(exc),
                        }
                    )

    async def close(self) -> None:
        self._subscribers.clear()
