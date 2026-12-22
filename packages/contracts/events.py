"""Typed event envelopes and structured Agent-to-Agent (A2A) messages."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field

from packages.contracts.enums import A2AMessageType, AgentCode, TrustLevel


class EventType(StrEnum):
    TASK_SUBMITTED = "task.submitted"
    WORKFLOW_CREATED = "workflow.created"
    WORKFLOW_PLAN_REQUESTED = "workflow.plan_requested"
    WORKFLOW_STATE_CHANGED = "workflow.state_changed"
    WORKFLOW_GRAPH_UPDATED = "workflow.graph_updated"
    WORKFLOW_COMPLETED = "workflow.completed"
    WORKFLOW_FAILED = "workflow.failed"
    SUBTASK_UPDATED = "subtask.updated"
    AGENT_STARTED = "agent.started"
    AGENT_PROGRESS = "agent.progress"
    AGENT_TOOL_CALLED = "agent.tool_called"
    AGENT_COMPLETED = "agent.completed"
    AGENT_FAILED = "agent.failed"
    A2A_MESSAGE_SENT = "a2a.message_sent"
    TOOL_EXECUTED = "tool.executed"
    APPROVAL_REQUESTED = "approval.requested"
    APPROVAL_DECIDED = "approval.decided"
    APPROVAL_EXPIRED = "approval.expired"
    DESKTOP_ACTION_EXECUTED = "desktop.action_executed"
    DESKTOP_ESTOP_TRIGGERED = "desktop.estop_triggered"
    DESKTOP_ESTOP_RESET = "desktop.estop_reset"
    MEMORY_RECORD_UPSERTED = "memory.record_upserted"
    NOTIFICATION_CREATED = "notification.created"
    AUDIT_RECORDED = "audit.recorded"


class EventEnvelope(BaseModel):
    event_id: str = Field(default_factory=lambda: f"evt_{uuid4().hex}")
    event_type: str
    source_service: str
    correlation_id: str = Field(default_factory=lambda: f"cor_{uuid4().hex}")
    idempotency_key: str | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    payload: dict[str, Any] = Field(default_factory=dict)


class A2AMessage(BaseModel):
    """Structured message exchanged between specialized agents."""

    message_id: str = Field(default_factory=lambda: f"a2a_{uuid4().hex}")
    workflow_id: str
    from_agent: AgentCode
    to_agent: AgentCode
    message_type: A2AMessageType
    correlation_id: str
    trust_level: TrustLevel = TrustLevel.SYSTEM_OBSERVED
    summary: str
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
