"""Resilience primitives: exponential backoff retries and circuit breakers."""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import TypeVar

T = TypeVar("T")


async def retry_async(
    fn: Callable[[], Awaitable[T]],
    *,
    max_retries: int = 2,
    base_delay_seconds: float = 0.25,
    max_delay_seconds: float = 5.0,
    retry_on: tuple[type[BaseException], ...] = (Exception,),
) -> T:
    """Execute async callable with exponential backoff and jitter."""
    attempt = 0
    while True:
        try:
            return await fn()
        except retry_on:
            if attempt >= max_retries:
                raise
            delay = min(max_delay_seconds, base_delay_seconds * (2**attempt))
            jitter = random.uniform(0.0, delay * 0.25)
            await asyncio.sleep(delay + jitter)
            attempt += 1


class BreakerState(StrEnum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class CircuitBreaker:
    def __init__(
        self,
        name: str,
        *,
        failure_threshold: int = 5,
        recovery_timeout_seconds: float = 30.0,
    ) -> None:
        self.name = name
        self.failure_threshold = failure_threshold
        self.recovery_timeout_seconds = recovery_timeout_seconds
        self.state = BreakerState.CLOSED
        self.failure_count = 0
        self.last_failure_ts: float = 0.0

    def allow_request(self) -> bool:
        if self.state == BreakerState.CLOSED:
            return True
        if self.state == BreakerState.OPEN:
            if (time.monotonic() - self.last_failure_ts) >= self.recovery_timeout_seconds:
                self.state = BreakerState.HALF_OPEN
                return True
            return False
        return True

    def record_success(self) -> None:
        self.failure_count = 0
        self.state = BreakerState.CLOSED

    def record_failure(self) -> None:
        self.failure_count += 1
        self.last_failure_ts = time.monotonic()
        if self.failure_count >= self.failure_threshold:
            self.state = BreakerState.OPEN
