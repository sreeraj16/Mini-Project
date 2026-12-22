"""Agent SDK: BaseAgent, BudgetTracker, ToolPermissionGuard, and A2A helper."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from packages.contracts.enums import A2AMessageType, AgentCode, TrustLevel
from packages.contracts.errors import ErrorCode, OrchestraError, PermissionDeniedError
from packages.contracts.events import A2AMessage
from packages.contracts.models import BudgetSpec, SelfEvaluation


@dataclass
class BudgetTracker:
    spec: BudgetSpec
    tokens_used: int = 0
    cost_usd: float = 0.0
    iterations: int = 0
    started_at: float = field(default_factory=time.monotonic)

    def check_iteration(self) -> None:
        self.iterations += 1
        if self.iterations > self.spec.max_iterations:
            raise OrchestraError(
                ErrorCode.BUDGET_EXCEEDED,
                f"Agent exceeded max_iterations ({self.spec.max_iterations}).",
                status_code=429,
            )
        elapsed = time.monotonic() - self.started_at
        if elapsed > self.spec.timeout_seconds:
            raise OrchestraError(
                ErrorCode.TIMEOUT,
                f"Agent exceeded timeout_seconds ({self.spec.timeout_seconds}s).",
                status_code=504,
            )

    def add_usage(self, tokens: int, cost_usd: float = 0.0) -> None:
        self.tokens_used += max(0, tokens)
        self.cost_usd += max(0.0, cost_usd)
        if self.tokens_used > self.spec.max_tokens:
            raise OrchestraError(
                ErrorCode.BUDGET_EXCEEDED,
                f"Agent exceeded max_tokens ({self.spec.max_tokens}).",
                status_code=429,
            )
        if self.cost_usd > self.spec.max_cost_usd:
            raise OrchestraError(
                ErrorCode.BUDGET_EXCEEDED,
                f"Agent exceeded max_cost_usd (${self.spec.max_cost_usd}).",
                status_code=429,
            )

    @property
    def duration_ms(self) -> int:
        return int((time.monotonic() - self.started_at) * 1000)


class ToolPermissionGuard:
    """Enforces strict per-agent tool allowlists in deterministic code (cannot be overridden by LLMs)."""

    def __init__(self, allowed_tools: dict[AgentCode, frozenset[str]]) -> None:
        self._allowed = allowed_tools

    def is_allowed(self, agent_code: AgentCode, tool_id: str) -> bool:
        return tool_id in self._allowed.get(agent_code, frozenset())

    def assert_allowed(self, agent_code: AgentCode, tool_id: str) -> None:
        if not self.is_allowed(agent_code, tool_id):
            raise PermissionDeniedError(
                f"Agent '{agent_code.value}' is not authorized to invoke tool '{tool_id}'.",
                details={"agent_code": agent_code.value, "tool_id": tool_id},
            )


@dataclass
class AgentExecutionContext:
    workflow_id: str
    subtask_id: str
    user_id: str
    correlation_id: str
    authorized_folder_scopes: list[dict[str, Any]]
    budget: BudgetTracker
    emit_a2a: Any | None = None
    emit_progress: Any | None = None

    async def send_a2a(
        self,
        from_agent: AgentCode,
        to_agent: AgentCode,
        message_type: A2AMessageType,
        summary: str,
        payload: dict[str, Any] | None = None,
        trust_level: TrustLevel = TrustLevel.SYSTEM_OBSERVED,
    ) -> A2AMessage:
        msg = A2AMessage(
            workflow_id=self.workflow_id,
            from_agent=from_agent,
            to_agent=to_agent,
            message_type=message_type,
            correlation_id=self.correlation_id,
            summary=summary,
            payload=payload or {},
            trust_level=trust_level,
        )
        if self.emit_a2a is not None:
            await self.emit_a2a(msg)
        return msg


@dataclass
class AgentOutput:
    status: str  # "completed" | "waiting_for_approval" | "failed"
    summary: str
    data: dict[str, Any] = field(default_factory=dict)
    evidence: dict[str, Any] = field(default_factory=dict)
    self_eval: SelfEvaluation | None = None


class BaseAgent(ABC):
    code: AgentCode
    name: str
    role_description: str

    @abstractmethod
    async def run(self, ctx: AgentExecutionContext, payload: dict[str, Any]) -> AgentOutput: ...

    def self_evaluate(self, output: AgentOutput) -> SelfEvaluation:
        checks = ["output_schema_present"]
        concerns: list[str] = []
        if output.evidence:
            checks.append("evidence_attached")
        else:
            concerns.append("missing_execution_evidence")
        confidence = 0.95 if not concerns else 0.7
        return SelfEvaluation(
            agent_code=self.code,
            confidence=confidence,
            checks_passed=checks,
            concerns=concerns,
            recommends_retry=False,
        )
