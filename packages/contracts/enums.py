"""Shared domain enumerations and strict workflow finite state machine."""

from __future__ import annotations

from enum import StrEnum


class TaskStatus(StrEnum):
    CREATED = "CREATED"
    PLANNING = "PLANNING"
    READY = "READY"
    RUNNING = "RUNNING"
    WAITING_FOR_APPROVAL = "WAITING_FOR_APPROVAL"
    PAUSED = "PAUSED"
    RETRYING = "RETRYING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


ALLOWED_TASK_TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.CREATED: frozenset({TaskStatus.PLANNING, TaskStatus.CANCELLED}),
    TaskStatus.PLANNING: frozenset({TaskStatus.READY, TaskStatus.FAILED, TaskStatus.CANCELLED}),
    TaskStatus.READY: frozenset({TaskStatus.RUNNING, TaskStatus.PAUSED, TaskStatus.CANCELLED}),
    TaskStatus.RUNNING: frozenset(
        {
            TaskStatus.WAITING_FOR_APPROVAL,
            TaskStatus.PAUSED,
            TaskStatus.RETRYING,
            TaskStatus.COMPLETED,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.WAITING_FOR_APPROVAL: frozenset(
        {
            TaskStatus.RUNNING,
            TaskStatus.PAUSED,
            TaskStatus.CANCELLED,
            TaskStatus.FAILED,
        }
    ),
    TaskStatus.PAUSED: frozenset({TaskStatus.RUNNING, TaskStatus.READY, TaskStatus.CANCELLED}),
    TaskStatus.RETRYING: frozenset({TaskStatus.RUNNING, TaskStatus.FAILED, TaskStatus.CANCELLED}),
    TaskStatus.COMPLETED: frozenset(),
    TaskStatus.FAILED: frozenset(),
    TaskStatus.CANCELLED: frozenset(),
}

TERMINAL_TASK_STATUSES: frozenset[TaskStatus] = frozenset(
    {TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED}
)


def is_valid_transition(current: TaskStatus, target: TaskStatus) -> bool:
    """Return True only when the FSM permits transitioning current -> target."""
    return target in ALLOWED_TASK_TRANSITIONS.get(current, frozenset())


class RiskLevel(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


RISK_ORDER: dict[RiskLevel, int] = {
    RiskLevel.LOW: 1,
    RiskLevel.MEDIUM: 2,
    RiskLevel.HIGH: 3,
}


class AgentCode(StrEnum):
    ORCHESTRATOR = "orchestrator"
    PLANNER = "planner"
    VOICE_ASSISTANT = "voice_assistant"
    RAG_KNOWLEDGE = "rag_knowledge"
    RESEARCH = "research"
    DESKTOP_VISION = "desktop_vision"
    DESKTOP = "desktop"
    BROWSER = "browser"
    FILE_MANAGEMENT = "file_management"
    DOCUMENT = "document"
    SPREADSHEET = "spreadsheet"
    CODING = "coding"
    EMAIL = "email"
    VALIDATION = "validation"
    SECURITY_POLICY = "security_policy"


class MemoryLayer(StrEnum):
    SHORT_TERM = "SHORT_TERM"
    LONG_TERM = "LONG_TERM"
    EPISODIC = "EPISODIC"
    SEMANTIC = "SEMANTIC"


class TrustLevel(StrEnum):
    USER_VERIFIED = "user_verified"
    SYSTEM_OBSERVED = "system_observed"
    UNTRUSTED_EXTERNAL = "untrusted_external"


class ApprovalStatus(StrEnum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    MODIFIED = "MODIFIED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class ApprovalDecisionType(StrEnum):
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    MODIFIED = "MODIFIED"


class UserRole(StrEnum):
    ADMIN = "admin"
    OPERATOR = "operator"
    VIEWER = "viewer"


class DesktopStrategy(StrEnum):
    UIA = "uia"
    APP_API = "app_api"
    CV_OCR = "cv_ocr"
    COORDINATE_FALLBACK = "coordinate_fallback"


class A2AMessageType(StrEnum):
    REQUEST = "request"
    RESPONSE = "response"
    DELEGATION = "delegation"
    CONFLICT_NOTICE = "conflict_notice"
    SELF_EVAL = "self_eval"
    VALIDATION_RESULT = "validation_result"
    ESCALATION = "escalation"


class NotificationSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"
    SUCCESS = "success"


class AuditOutcome(StrEnum):
    SUCCESS = "success"
    DENIED = "denied"
    FAILURE = "failure"
