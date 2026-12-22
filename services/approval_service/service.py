"""K. Human Approval Service — risk classification, action previews, HITL pause/resume, real SMTP sender."""

from __future__ import annotations

import smtplib
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.enums import (
    ApprovalDecisionType,
    ApprovalStatus,
    AuditOutcome,
    NotificationSeverity,
    RiskLevel,
)
from packages.contracts.errors import (
    CredentialsRequiredError,
    ErrorCode,
    OrchestraError,
)
from packages.contracts.events import EventEnvelope, EventType
from packages.contracts.models import ActionPreview
from packages.core.config import Settings
from packages.core.db_models import ApprovalDecisionRow, ApprovalRequestRow
from packages.core.ports import MessageBrokerPort
from services.notification_service.service import NotificationService
from services.observability_service.service import AuditService

# Hard-coded immutable minimum risk levels — agents CANNOT lower these.
MANDATORY_HIGH_RISK_ACTIONS = frozenset(
    {
        "email.send",
        "file.delete",
        "system.install",
        "finance.transaction",
        "document.share_external",
        "admin.execute",
    }
)
DEFAULT_MEDIUM_RISK_ACTIONS = frozenset(
    {
        "fs.organize",
        "fs.move",
        "fs.rename",
        "doc.modify",
        "desktop.input",
        "settings.change",
    }
)


def classify_action_risk(action_type: str) -> RiskLevel:
    key = action_type.lower().strip()
    if key in MANDATORY_HIGH_RISK_ACTIONS:
        return RiskLevel.HIGH
    if key in DEFAULT_MEDIUM_RISK_ACTIONS:
        return RiskLevel.MEDIUM
    return RiskLevel.LOW


def requires_human_approval(action_type: str, *, auto_approve_medium: bool = False) -> bool:
    level = classify_action_risk(action_type)
    if level == RiskLevel.HIGH:
        return True
    if level == RiskLevel.MEDIUM:
        return not auto_approve_medium
    return False


class ApprovalService:
    def __init__(
        self,
        broker: MessageBrokerPort,
        notifications: NotificationService,
        audit: AuditService,
        settings: Settings,
    ) -> None:
        self._broker = broker
        self._notifications = notifications
        self._audit = audit
        self._settings = settings

    async def request_approval(
        self,
        session: AsyncSession,
        *,
        workflow_id: str,
        subtask_id: str,
        user_id: str,
        requesting_agent_code: str,
        action_type: str,
        affected_resource: str,
        reason: str,
        preview: ActionPreview,
        proposed_payload: dict[str, Any],
        evidence: dict[str, Any] | None = None,
        expires_hours: int = 24,
    ) -> ApprovalRequestRow:
        # Always compute authoritative risk server-side (ignore any lower claim by an agent).
        enforced_risk = classify_action_risk(action_type)
        if preview.risk_level != enforced_risk:
            preview = preview.model_copy(update={"risk_level": enforced_risk})

        req = ApprovalRequestRow(
            workflow_id=workflow_id,
            subtask_id=subtask_id,
            user_id=user_id,
            requesting_agent_code=requesting_agent_code,
            action_type=action_type,
            affected_resource=affected_resource,
            reason=reason,
            risk_level=enforced_risk.value,
            evidence_json=evidence or {},
            preview_json=preview.model_dump(mode="json"),
            proposed_payload_json=proposed_payload,
            status=ApprovalStatus.PENDING.value,
            expires_at=datetime.now(UTC) + timedelta(hours=expires_hours),
        )
        session.add(req)
        await session.flush()

        await self._notifications.create(
            session,
            user_id=user_id,
            severity=NotificationSeverity.WARNING if enforced_risk == RiskLevel.MEDIUM else NotificationSeverity.CRITICAL,
            title=f"Approval Required ({enforced_risk.value}): {action_type}",
            message=reason,
            category="approval",
            action_url=f"/approvals/{req.id}",
            related_entity_id=req.id,
        )
        await self._audit.record(
            session,
            event_type="approval.requested",
            actor_type="agent",
            actor_id=requesting_agent_code,
            user_id=user_id,
            resource_type="approval",
            resource_id=req.id,
            action=action_type,
            risk_level=enforced_risk,
            details={"workflow_id": workflow_id, "affected_resource": affected_resource},
        )
        await self._broker.publish(
            EventEnvelope(
                event_type=EventType.APPROVAL_REQUESTED.value,
                source_service="approval_service",
                payload={
                    "approval_id": req.id,
                    "workflow_id": workflow_id,
                    "subtask_id": subtask_id,
                    "action_type": action_type,
                    "risk_level": enforced_risk.value,
                    "affected_resource": affected_resource,
                },
            )
        )
        return req

    async def decide(
        self,
        session: AsyncSession,
        *,
        approval_id: str,
        decided_by: str,
        decision: ApprovalDecisionType,
        comment: str = "",
        modified_payload: dict[str, Any] | None = None,
    ) -> tuple[ApprovalRequestRow, ApprovalDecisionRow]:
        req = await session.get(ApprovalRequestRow, approval_id)
        if req is None:
            raise OrchestraError(ErrorCode.NOT_FOUND, f"Approval '{approval_id}' not found.", status_code=404)
        if req.status != ApprovalStatus.PENDING.value:
            raise OrchestraError(
                ErrorCode.CONFLICT,
                f"Approval '{approval_id}' is already resolved with status '{req.status}'.",
                status_code=409,
            )
        now = datetime.now(UTC)
        exp = req.expires_at if req.expires_at.tzinfo else req.expires_at.replace(tzinfo=UTC)
        if exp <= now:
            req.status = ApprovalStatus.EXPIRED.value
            await session.flush()
            raise OrchestraError(ErrorCode.CONFLICT, "Approval request has expired.", status_code=409)

        req.status = decision.value
        req.resolved_at = now
        dec = ApprovalDecisionRow(
            approval_request_id=req.id,
            decided_by=decided_by,
            decision=decision.value,
            modified_payload_json=modified_payload,
            comment=comment,
        )
        session.add(dec)
        await session.flush()

        await self._audit.record(
            session,
            event_type="approval.decided",
            actor_type="user",
            actor_id=decided_by,
            user_id=req.user_id,
            resource_type="approval",
            resource_id=req.id,
            action=decision.value.lower(),
            outcome=AuditOutcome.SUCCESS if decision != ApprovalDecisionType.REJECTED else AuditOutcome.DENIED,
            risk_level=RiskLevel(req.risk_level),
            details={"workflow_id": req.workflow_id, "comment": comment},
        )
        await self._broker.publish(
            EventEnvelope(
                event_type=EventType.APPROVAL_DECIDED.value,
                source_service="approval_service",
                payload={
                    "approval_id": req.id,
                    "workflow_id": req.workflow_id,
                    "decision": decision.value,
                    "decided_by": decided_by,
                },
            )
        )
        return req, dec

    async def list_requests(
        self,
        session: AsyncSession,
        *,
        user_id: str | None = None,
        status: str | None = None,
    ) -> list[ApprovalRequestRow]:
        stmt = select(ApprovalRequestRow).order_by(desc(ApprovalRequestRow.created_at))
        if user_id:
            stmt = stmt.where(ApprovalRequestRow.user_id == user_id)
        if status:
            stmt = stmt.where(ApprovalRequestRow.status == status)
        return list((await session.execute(stmt)).scalars().all())

    def send_email_smtp(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Real SMTP send — NEVER fakes sending when SMTP credentials are absent."""
        if not self._settings.smtp_host or not self._settings.smtp_from:
            raise CredentialsRequiredError(
                provider="smtp",
                code=ErrorCode.SMTP_NOT_CONFIGURED,
                message=(
                    "SMTP transport is not configured. Approval was recorded, and the verified .eml draft "
                    "is saved locally. Set ORCHESTRA_SMTP_HOST and ORCHESTRA_SMTP_FROM in .env to send live email."
                ),
            )
        msg = EmailMessage()
        msg["From"] = self._settings.smtp_from
        msg["To"] = payload["to"]
        msg["Subject"] = payload["subject"]
        msg.set_content(payload["body"])

        for att_path_str in payload.get("attachments", []):
            att_path = Path(att_path_str)
            if att_path.exists():
                msg.add_attachment(
                    att_path.read_bytes(),
                    maintype="application",
                    subtype="octet-stream",
                    filename=att_path.name,
                )

        with smtplib.SMTP(self._settings.smtp_host, self._settings.smtp_port, timeout=20) as smtp:
            if self._settings.smtp_use_tls:
                smtp.starttls()
            if self._settings.smtp_username and self._settings.smtp_password:
                smtp.login(self._settings.smtp_username, self._settings.smtp_password)
            smtp.send_message(msg)
        return {"sent": True, "to": payload["to"], "subject": payload["subject"]}
