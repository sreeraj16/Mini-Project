"""Clean-architecture ports separating core domain logic from infrastructure."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from typing import Any

from packages.contracts.events import EventEnvelope

EventHandler = Callable[[EventEnvelope], Awaitable[None]]


class MessageBrokerPort(ABC):
    @abstractmethod
    async def publish(self, event: EventEnvelope) -> None: ...

    @abstractmethod
    async def subscribe(self, pattern: str, handler: EventHandler) -> None: ...

    @abstractmethod
    async def close(self) -> None: ...


class CachePort(ABC):
    @abstractmethod
    async def get(self, key: str) -> Any | None: ...

    @abstractmethod
    async def set(self, key: str, value: Any, ttl_seconds: int | None = None) -> None: ...

    @abstractmethod
    async def delete(self, key: str) -> None: ...

    @abstractmethod
    async def acquire_lock(self, key: str, owner: str, ttl_seconds: int = 30) -> bool: ...

    @abstractmethod
    async def release_lock(self, key: str, owner: str) -> bool: ...


class LLMProviderPort(ABC):
    @property
    @abstractmethod
    def provider_name(self) -> str: ...

    @property
    @abstractmethod
    def is_configured(self) -> bool: ...

    @abstractmethod
    async def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.2,
        max_tokens: int = 2048,
    ) -> dict[str, Any]: ...


class VectorStorePort(ABC):
    @abstractmethod
    async def upsert(
        self,
        collection: str,
        point_id: str,
        text: str,
        payload: dict[str, Any],
    ) -> None: ...

    @abstractmethod
    async def search(
        self,
        collection: str,
        query: str,
        *,
        user_id: str,
        limit: int = 5,
    ) -> list[dict[str, Any]]: ...

    @abstractmethod
    async def delete(self, collection: str, point_id: str) -> None: ...
