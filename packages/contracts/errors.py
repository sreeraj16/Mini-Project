"""Standard error envelopes and domain exceptions for ORCHESTRA AI."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class ErrorCode(StrEnum):
    VALIDATION_ERROR = "VALIDATION_ERROR"
    UNAUTHORIZED = "UNAUTHORIZED"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"
    INVALID_STATE_TRANSITION = "INVALID_STATE_TRANSITION"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    FOLDER_SCOPE_VIOLATION = "FOLDER_SCOPE_VIOLATION"
    APP_PERMISSION_DENIED = "APP_PERMISSION_DENIED"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    ESTOP_ACTIVE = "ESTOP_ACTIVE"
    LLM_CREDENTIALS_REQUIRED = "LLM_CREDENTIALS_REQUIRED"
    SMTP_NOT_CONFIGURED = "SMTP_NOT_CONFIGURED"
    RESOURCE_CONFLICT = "RESOURCE_CONFLICT"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    TIMEOUT = "TIMEOUT"
    DEPENDENCY_UNAVAILABLE = "DEPENDENCY_UNAVAILABLE"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class ErrorDetail(BaseModel):
    code: ErrorCode
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    correlation_id: str | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ErrorEnvelope(BaseModel):
    error: ErrorDetail


class OrchestraError(Exception):
    """Base domain exception mapped cleanly to HTTP error envelopes."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}

    def to_envelope(self, correlation_id: str | None = None) -> ErrorEnvelope:
        return ErrorEnvelope(
            error=ErrorDetail(
                code=self.code,
                message=self.message,
                details=self.details,
                correlation_id=correlation_id,
            )
        )


class InvalidStateTransitionError(OrchestraError):
    def __init__(self, current: str, target: str, entity: str = "workflow") -> None:
        super().__init__(
            ErrorCode.INVALID_STATE_TRANSITION,
            f"Cannot transition {entity} from '{current}' to '{target}'.",
            status_code=409,
            details={"entity": entity, "current": current, "target": target},
        )


class PermissionDeniedError(OrchestraError):
    def __init__(self, message: str, *, code: ErrorCode = ErrorCode.PERMISSION_DENIED, details: dict[str, Any] | None = None) -> None:
        super().__init__(code, message, status_code=403, details=details)


class ApprovalRequiredError(OrchestraError):
    def __init__(self, message: str, approval_id: str, risk_level: str, workflow_id: str) -> None:
        super().__init__(
            ErrorCode.APPROVAL_REQUIRED,
            message,
            status_code=202,
            details={
                "approval_id": approval_id,
                "risk_level": risk_level,
                "workflow_id": workflow_id,
            },
        )


class EmergencyStopActiveError(OrchestraError):
    def __init__(self, message: str = "Global Emergency Stop (E-STOP) is active. All desktop automation is halted.") -> None:
        super().__init__(ErrorCode.ESTOP_ACTIVE, message, status_code=423)


class CredentialsRequiredError(OrchestraError):
    def __init__(self, provider: str, message: str, *, code: ErrorCode = ErrorCode.LLM_CREDENTIALS_REQUIRED) -> None:
        super().__init__(
            code,
            message,
            status_code=503,
            details={"provider": provider},
        )


class ResourceConflictError(OrchestraError):
    def __init__(self, resource_key: str, owner: str) -> None:
        super().__init__(
            ErrorCode.RESOURCE_CONFLICT,
            f"Resource '{resource_key}' is currently locked by '{owner}'.",
            status_code=409,
            details={"resource_key": resource_key, "owner": owner},
        )
