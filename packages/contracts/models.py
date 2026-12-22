"""Core shared Pydantic v2 DTOs used across services and API boundaries."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from packages.contracts.enums import AgentCode, RiskLevel, TaskStatus, UserRole


class HealthStatus(BaseModel):
    status: str = "ok"
    service: str
    version: str = "0.1.0"
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    dependencies: dict[str, dict[str, Any]] = Field(default_factory=dict)


class UserPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    display_name: str
    role: UserRole
    is_active: bool
    created_at: datetime


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in_seconds: int


class BudgetSpec(BaseModel):
    max_tokens: int = Field(default=32000, ge=256)
    max_cost_usd: float = Field(default=1.0, ge=0.0)
    max_iterations: int = Field(default=8, ge=1, le=50)
    timeout_seconds: int = Field(default=120, ge=5, le=1800)
    max_retries: int = Field(default=2, ge=0, le=5)


class ActionPreview(BaseModel):
    """Human-readable pre-execution preview attached to sensitive approvals."""

    summary: str
    action_type: str
    risk_level: RiskLevel
    affected_paths: list[str] = Field(default_factory=list)
    affected_app: str | None = None
    before_state: dict[str, Any] = Field(default_factory=dict)
    after_state: dict[str, Any] = Field(default_factory=dict)
    reversible: bool = True
    evidence_hashes: dict[str, str] = Field(default_factory=dict)


class PlanNode(BaseModel):
    task_key: str
    title: str
    description: str
    assigned_agent: AgentCode
    depends_on: list[str] = Field(default_factory=list)
    parallel_group: int = 0
    risk_level: RiskLevel = RiskLevel.LOW
    requires_approval: bool = False
    estimated_seconds: int = 10
    tool_hints: list[str] = Field(default_factory=list)
    params: dict[str, Any] = Field(default_factory=dict)


class ExecutionPlan(BaseModel):
    plan_version: int = 1
    planner_mode: str = "deterministic"  # "llm:<provider>" or "deterministic_structured"
    goal: str
    complexity: str = "medium"
    nodes: list[PlanNode] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class SelfEvaluation(BaseModel):
    agent_code: AgentCode
    confidence: float = Field(ge=0.0, le=1.0)
    checks_passed: list[str] = Field(default_factory=list)
    concerns: list[str] = Field(default_factory=list)
    recommends_retry: bool = False


class FolderScopeCreate(BaseModel):
    path: str
    label: str
    allow_read: bool = True
    allow_write: bool = False
    allow_move: bool = False
    allow_delete: bool = False


class AppPermissionCreate(BaseModel):
    app_name: str
    executable_path: str
    window_class_pattern: str = "*"
    allow_launch: bool = True
    allow_focus: bool = True
    allow_input: bool = False
    allow_capture: bool = True
    max_risk_auto: RiskLevel = RiskLevel.LOW


class WorkflowReplayEventDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    workflow_id: str
    seq_no: int
    event_type: str
    actor: str
    payload: dict[str, Any]
    checkpoint_ref: str | None = None
    created_at: datetime


class TaskTransitionDTO(BaseModel):
    workflow_id: str
    previous_status: TaskStatus
    new_status: TaskStatus
    reason: str
    version: int
