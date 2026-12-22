"""N. Observability & Audit Service — tamper-evident hash-chained audit ledger and analytics."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.enums import AuditOutcome, RiskLevel
from packages.core.db_models import (
    AgentExecutionRow,
    ApprovalRequestRow,
    AuditEventRow,
    SystemConfigRow,
    WorkflowExecutionRow,
)
from packages.core.logging import correlation_id_ctx, redact_sensitive, trace_id_ctx
from packages.core.security import compute_audit_hash

GENESIS_HASH = "0" * 64


class AuditService:
    """Append-only SHA-256 hash-chained audit log service."""

    async def record(
        self,
        session: AsyncSession,
        *,
        event_type: str,
        actor_type: str,
        actor_id: str,
        resource_type: str,
        resource_id: str,
        action: str,
        outcome: AuditOutcome = AuditOutcome.SUCCESS,
        risk_level: RiskLevel = RiskLevel.LOW,
        user_id: str | None = None,
        details: dict[str, Any] | None = None,
        correlation_id: str | None = None,
        trace_id: str | None = None,
    ) -> AuditEventRow:
        latest_stmt = select(AuditEventRow.entry_hash).order_by(desc(AuditEventRow.created_at), desc(AuditEventRow.id)).limit(1)
        prev_hash = (await session.execute(latest_stmt)).scalar_one_or_none() or GENESIS_HASH
        sanitized_details = redact_sensitive(details or {})
        now = datetime.now(UTC)
        corr = correlation_id or correlation_id_ctx.get()
        trace = trace_id or trace_id_ctx.get()

        canonical_payload = {
            "user_id": user_id,
            "actor_type": actor_type,
            "actor_id": actor_id,
            "event_type": event_type,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "action": action,
            "outcome": outcome.value,
            "risk_level": risk_level.value,
            "details": sanitized_details,
            "correlation_id": corr,
            "trace_id": trace,
            "created_at": now.isoformat(),
        }
        entry_hash = compute_audit_hash(prev_hash, canonical_payload)
        row = AuditEventRow(
            user_id=user_id,
            actor_type=actor_type,
            actor_id=actor_id,
            event_type=event_type,
            resource_type=resource_type,
            resource_id=resource_id,
            action=action,
            outcome=outcome.value,
            risk_level=risk_level.value,
            details_json=sanitized_details,
            correlation_id=corr,
            trace_id=trace,
            prev_hash=prev_hash,
            entry_hash=entry_hash,
            created_at=now,
        )
        session.add(row)
        await session.flush()
        return row

    async def verify_chain(self, session: AsyncSession) -> dict[str, Any]:
        stmt = select(AuditEventRow).order_by(AuditEventRow.created_at.asc(), AuditEventRow.id.asc())
        rows = (await session.execute(stmt)).scalars().all()
        expected_prev = GENESIS_HASH
        for idx, row in enumerate(rows):
            if row.prev_hash != expected_prev:
                return {
                    "valid": False,
                    "checked": idx + 1,
                    "broken_event_id": row.id,
                    "reason": "prev_hash_mismatch",
                }
            canonical_payload = {
                "user_id": row.user_id,
                "actor_type": row.actor_type,
                "actor_id": row.actor_id,
                "event_type": row.event_type,
                "resource_type": row.resource_type,
                "resource_id": row.resource_id,
                "action": row.action,
                "outcome": row.outcome,
                "risk_level": row.risk_level,
                "details": row.details_json,
                "correlation_id": row.correlation_id,
                "trace_id": row.trace_id,
                "created_at": row.created_at.replace(tzinfo=UTC).isoformat()
                if row.created_at.tzinfo is None
                else row.created_at.isoformat(),
            }
            recomputed = compute_audit_hash(expected_prev, canonical_payload)
            if recomputed != row.entry_hash:
                return {
                    "valid": False,
                    "checked": idx + 1,
                    "broken_event_id": row.id,
                    "reason": "entry_hash_mismatch",
                }
            expected_prev = row.entry_hash
        return {"valid": True, "checked": len(rows), "broken_event_id": None, "reason": None}

    async def list_events(
        self,
        session: AsyncSession,
        *,
        user_id: str | None = None,
        event_type: str | None = None,
        limit: int = 100,
    ) -> list[AuditEventRow]:
        stmt = select(AuditEventRow).order_by(desc(AuditEventRow.created_at)).limit(min(limit, 500))
        if user_id:
            stmt = stmt.where(AuditEventRow.user_id == user_id)
        if event_type:
            stmt = stmt.where(AuditEventRow.event_type == event_type)
        return list((await session.execute(stmt)).scalars().all())

    async def analytics_summary(self, session: AsyncSession, *, user_id: str | None = None) -> dict[str, Any]:
        wf_stmt = select(WorkflowExecutionRow.status, func.count(WorkflowExecutionRow.id)).group_by(
            WorkflowExecutionRow.status
        )
        if user_id:
            wf_stmt = wf_stmt.where(WorkflowExecutionRow.user_id == user_id)
        status_counts = {status: count for status, count in (await session.execute(wf_stmt)).all()}

        tok_stmt = select(
            func.coalesce(func.sum(WorkflowExecutionRow.total_tokens), 0),
            func.coalesce(func.sum(WorkflowExecutionRow.total_cost_usd), 0.0),
            func.coalesce(func.avg(WorkflowExecutionRow.duration_ms), 0.0),
        )
        if user_id:
            tok_stmt = tok_stmt.where(WorkflowExecutionRow.user_id == user_id)
        total_tokens, total_cost, avg_duration = (await session.execute(tok_stmt)).one()

        pending_stmt = select(func.count(ApprovalRequestRow.id)).where(ApprovalRequestRow.status == "PENDING")
        if user_id:
            pending_stmt = pending_stmt.where(ApprovalRequestRow.user_id == user_id)
        pending_approvals = (await session.execute(pending_stmt)).scalar_one()

        active_agents_stmt = select(func.count(AgentExecutionRow.id)).where(AgentExecutionRow.status == "RUNNING")
        active_agents = (await session.execute(active_agents_stmt)).scalar_one()

        return {
            "workflows_by_status": status_counts,
            "active_workflows": sum(
                status_counts.get(s, 0) for s in ("PLANNING", "READY", "RUNNING", "RETRYING")
            ),
            "pending_approvals": pending_approvals,
            "completed_tasks": status_counts.get("COMPLETED", 0),
            "failed_executions": status_counts.get("FAILED", 0),
            "running_agents": active_agents,
            "total_tokens": int(total_tokens),
            "total_cost_usd": round(float(total_cost), 6),
            "avg_latency_ms": round(float(avg_duration), 2),
        }

    async def get_settings(self, session: AsyncSession) -> list[SystemConfigRow]:
        stmt = select(SystemConfigRow).order_by(SystemConfigRow.category, SystemConfigRow.key)
        return list((await session.execute(stmt)).scalars().all())

    async def upsert_setting(
        self,
        session: AsyncSession,
        *,
        key: str,
        value: dict[str, Any],
        category: str = "general",
        is_secret: bool = False,
        description: str = "",
        updated_by: str | None = None,
    ) -> SystemConfigRow:
        stmt = select(SystemConfigRow).where(SystemConfigRow.key == key)
        row = (await session.execute(stmt)).scalar_one_or_none()
        safe_val = redact_sensitive(value) if is_secret else value
        if row is None:
            row = SystemConfigRow(
                key=key,
                value_json=safe_val,
                category=category,
                is_secret=is_secret,
                description=description,
                updated_by=updated_by,
            )
            session.add(row)
        else:
            row.value_json = safe_val
            row.category = category
            row.is_secret = is_secret
            row.description = description
            row.updated_by = updated_by
        await session.flush()
        return row
