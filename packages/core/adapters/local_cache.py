"""Local TTL in-memory cache implementing CachePort (Redis-compatible interface)."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from packages.core.ports import CachePort


class InMemoryCache(CachePort):
    def __init__(self) -> None:
        self._store: dict[str, tuple[Any, float | None]] = {}
        self._locks: dict[str, tuple[str, float]] = {}
        self._guard = asyncio.Lock()

    def _is_expired(self, expires_at: float | None) -> bool:
        return expires_at is not None and time.monotonic() >= expires_at

    async def get(self, key: str) -> Any | None:
        async with self._guard:
            entry = self._store.get(key)
            if entry is None:
                return None
            value, expires_at = entry
            if self._is_expired(expires_at):
                self._store.pop(key, None)
                return None
            return value

    async def set(self, key: str, value: Any, ttl_seconds: int | None = None) -> None:
        async with self._guard:
            expires_at = (time.monotonic() + ttl_seconds) if ttl_seconds is not None else None
            self._store[key] = (value, expires_at)

    async def delete(self, key: str) -> None:
        async with self._guard:
            self._store.pop(key, None)

    async def acquire_lock(self, key: str, owner: str, ttl_seconds: int = 30) -> bool:
        async with self._guard:
            now = time.monotonic()
            existing = self._locks.get(key)
            if existing is None or now >= existing[1] or existing[0] == owner:
                self._locks[key] = (owner, now + ttl_seconds)
                return True
            return False

    async def release_lock(self, key: str, owner: str) -> bool:
        async with self._guard:
            existing = self._locks.get(key)
            if existing is None:
                return True
            if existing[0] != owner:
                return False
            self._locks.pop(key, None)
            return True
