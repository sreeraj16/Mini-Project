"""Phase 2 foundation unit & contract tests."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from packages.contracts import (
    EventEnvelope,
    InvalidStateTransitionError,
    TaskStatus,
    UserRole,
    is_valid_transition,
)
from packages.core.adapters.llm_provider import ConfigurableLLMProvider
from packages.core.adapters.local_bus import LocalAsyncEventBus
from packages.core.adapters.local_cache import InMemoryCache
from packages.core.config import Settings
from packages.core.database import DatabaseManager
from packages.core.estop import EmergencyStopController
from packages.core.resilience import BreakerState, CircuitBreaker, retry_async
from services.auth_service.service import AuthService
from services.observability_service.service import AuditService


def test_workflow_fsm_valid_and_invalid_transitions() -> None:
    assert is_valid_transition(TaskStatus.CREATED, TaskStatus.PLANNING)
    assert is_valid_transition(TaskStatus.RUNNING, TaskStatus.WAITING_FOR_APPROVAL)
    assert is_valid_transition(TaskStatus.WAITING_FOR_APPROVAL, TaskStatus.RUNNING)
    assert is_valid_transition(TaskStatus.RUNNING, TaskStatus.COMPLETED)

    assert not is_valid_transition(TaskStatus.CREATED, TaskStatus.COMPLETED)
    assert not is_valid_transition(TaskStatus.COMPLETED, TaskStatus.RUNNING)
    assert not is_valid_transition(TaskStatus.CANCELLED, TaskStatus.READY)
    assert not is_valid_transition(TaskStatus.WAITING_FOR_APPROVAL, TaskStatus.COMPLETED)

    err = InvalidStateTransitionError("CREATED", "COMPLETED")
    assert err.status_code == 409
    assert err.to_envelope("cor_1").error.code.value == "INVALID_STATE_TRANSITION"


async def test_local_event_bus_idempotency_and_dlq() -> None:
    bus = LocalAsyncEventBus()
    received: list[str] = []

    async def ok_handler(event: EventEnvelope) -> None:
        received.append(event.event_id)

    async def bad_handler(event: EventEnvelope) -> None:
        raise RuntimeError("boom")

    await bus.subscribe("workflow.*", ok_handler)
    await bus.subscribe("workflow.failed", bad_handler)

    evt1 = EventEnvelope(
        event_id="e1",
        event_type="workflow.created",
        source_service="test",
        idempotency_key="idem-1",
    )
    evt_dup = EventEnvelope(
        event_id="e2",
        event_type="workflow.created",
        source_service="test",
        idempotency_key="idem-1",
    )
    evt_fail = EventEnvelope(
        event_id="e3",
        event_type="workflow.failed",
        source_service="test",
        idempotency_key="idem-2",
    )
    await bus.publish(evt1)
    await bus.publish(evt_dup)
    await bus.publish(evt_fail)

    assert received == ["e1", "e3"]
    assert len(bus.dead_letter_queue) == 1
    assert "boom" in bus.dead_letter_queue[0]["error"]


async def test_cache_ttl_and_locks() -> None:
    cache = InMemoryCache()
    await cache.set("k1", {"a": 1}, ttl_seconds=60)
    assert await cache.get("k1") == {"a": 1}

    assert await cache.acquire_lock("res:1", "wf_a", ttl_seconds=30)
    assert not await cache.acquire_lock("res:1", "wf_b", ttl_seconds=30)
    assert not await cache.release_lock("res:1", "wf_b")
    assert await cache.release_lock("res:1", "wf_a")
    assert await cache.acquire_lock("res:1", "wf_b", ttl_seconds=30)


async def test_retry_and_circuit_breaker() -> None:
    attempts = 0

    async def flaky() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise ValueError("transient")
        return "ok"

    result = await retry_async(flaky, max_retries=3, base_delay_seconds=0.01)
    assert result == "ok"
    assert attempts == 3

    breaker = CircuitBreaker("test", failure_threshold=2, recovery_timeout_seconds=0.05)
    assert breaker.allow_request()
    breaker.record_failure()
    breaker.record_failure()
    assert breaker.state == BreakerState.OPEN
    assert not breaker.allow_request()
    await asyncio.sleep(0.06)
    assert breaker.allow_request()
    assert breaker.state == BreakerState.HALF_OPEN
    breaker.record_success()
    assert breaker.state == BreakerState.CLOSED


async def test_llm_provider_never_fabricates_without_credentials() -> None:
    settings = Settings(llm_provider="openai", openai_api_key="")
    provider = ConfigurableLLMProvider(settings)
    assert not provider.is_configured
    with pytest.raises(Exception) as exc_info:
        await provider.complete("sys", "hello")
    assert "not configured" in str(exc_info.value).lower()


def test_estop_persistence_and_guard(tmp_path: Path) -> None:
    estop = EmergencyStopController(tmp_path / "estop.flag")
    assert not estop.is_active()
    estop.assert_not_stopped()

    estop.trigger("runaway click detected", "operator-1")
    assert estop.is_active()
    with pytest.raises(Exception) as exc_info:
        estop.assert_not_stopped()
    assert "emergency stop" in str(exc_info.value).lower()

    estop.reset("verified safe", "admin-1")
    assert not estop.is_active()
    estop.assert_not_stopped()


async def test_auth_lifecycle_and_audit_hash_chain(tmp_path: Path) -> None:
    db_file = tmp_path / "test_orchestra.db"
    db = DatabaseManager(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    await db.init_schema()
    assert await db.health_check()

    settings = Settings(
        jwt_secret="super-secret-test-key-with-sufficient-entropy-123456",
        data_dir=str(tmp_path),
        artifacts_dir=str(tmp_path / "artifacts"),
        estop_file=str(tmp_path / "estop.flag"),
    )
    audit = AuditService()
    auth = AuthService(settings, audit)

    async with db.session_factory() as session:
        user = await auth.register_user(
            session,
            email="Architect@Example.com",
            display_name="Lead Architect",
            password="StrongPassword!123",
            role=UserRole.ADMIN,
        )
        await session.commit()
        assert user.email == "architect@example.com"

        logged_user, tokens = await auth.authenticate(
            session,
            email="architect@example.com",
            password="StrongPassword!123",
            client_info="pytest",
        )
        await session.commit()
        assert logged_user.id == user.id

        resolved = await auth.get_user_from_access_token(session, tokens.access_token)
        assert resolved.id == user.id

        rotated = await auth.refresh(session, tokens.refresh_token)
        await session.commit()
        assert rotated.refresh_token != tokens.refresh_token

        # Old refresh token must be rejected after rotation
        with pytest.raises(Exception):
            await auth.refresh(session, tokens.refresh_token)

        chain = await audit.verify_chain(session)
        assert chain["valid"] is True
        assert chain["checked"] >= 2

    await db.dispose()
