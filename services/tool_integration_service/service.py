"""I. Tool Integration Service — permission-aware tool catalog & auditable dispatcher."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.agent_sdk.base import ToolPermissionGuard
from packages.contracts.enums import AgentCode, RiskLevel
from packages.contracts.errors import ErrorCode, OrchestraError
from packages.core.db_models import ToolDefinitionRow, ToolExecutionRow
from packages.core.logging import correlation_id_ctx, redact_sensitive
from services.approval_service.service import classify_action_risk

DEFAULT_TOOLS: list[dict[str, Any]] = [
    {"tool_id": "fs.scan", "name": "Scoped Folder Scanner", "category": "filesystem", "description": "Enumerate files strictly inside user-authorized folder scopes.", "required_permission": "allow_read", "risk_level": "LOW"},
    {"tool_id": "fs.read_meta", "name": "File Metadata Reader", "category": "filesystem", "description": "Read metadata and checksums of authorized files.", "required_permission": "allow_read", "risk_level": "LOW"},
    {"tool_id": "fs.organize", "name": "Folder Organizer", "category": "filesystem", "description": "Move or rename files inside authorized scopes (MEDIUM policy).", "required_permission": "allow_move", "risk_level": "MEDIUM"},
    {"tool_id": "csv.analyze", "name": "CSV Statistical Profiler", "category": "analytics", "description": "Profile CSV datasets deterministically (min/max/mean/median/stdev/missing).", "required_permission": "allow_read", "risk_level": "LOW"},
    {"tool_id": "excel.create", "name": "Excel Workbook Builder", "category": "documents", "description": "Generate real .xlsx workbooks with formulas and embedded charts.", "required_permission": "artifacts_write", "risk_level": "LOW"},
    {"tool_id": "word.create", "name": "Word Report Generator", "category": "documents", "description": "Generate real structured .docx reports with tables and checksums.", "required_permission": "artifacts_write", "risk_level": "LOW"},
    {"tool_id": "artifact.validate", "name": "Independent Artifact Validator", "category": "validation", "description": "Re-open and verify disk artifacts, SHA-256 hashes, and schemas.", "required_permission": "artifacts_read", "risk_level": "LOW"},
    {"tool_id": "email.draft", "name": "Email Draft Builder", "category": "email", "description": "Create unsent .eml draft files with attachments metadata.", "required_permission": "email_draft", "risk_level": "LOW"},
    {"tool_id": "email.send", "name": "SMTP Email Sender", "category": "email", "description": "Send outbound email via configured SMTP (mandatory HIGH approval).", "required_permission": "email_send", "risk_level": "HIGH"},
    {"tool_id": "desktop.list_windows", "name": "Windows Window Enumerator", "category": "desktop", "description": "Enumerate visible Windows top-level windows & dialogs via Win32 API.", "required_permission": "allow_focus", "risk_level": "LOW"},
    {"tool_id": "desktop.launch", "name": "Allowlisted App Launcher", "category": "desktop", "description": "Launch allowlisted Windows apps with pre/post verification and E-STOP.", "required_permission": "allow_launch", "risk_level": "LOW"},
    {"tool_id": "desktop.focus", "name": "Window Focus Controller", "category": "desktop", "description": "Focus allowlisted Windows window with E-STOP guard.", "required_permission": "allow_focus", "risk_level": "LOW"},
    {"tool_id": "desktop.inspect_ui", "name": "UIA Accessibility Inspector", "category": "desktop", "description": "Read UI Automation tree / window state safely.", "required_permission": "allow_focus", "risk_level": "LOW"},
    {"tool_id": "desktop.capture", "name": "Screen Capture Tool", "category": "desktop", "description": "Capture screen evidence for pre/post verification.", "required_permission": "allow_capture", "risk_level": "LOW"},
    {"tool_id": "policy.scan_injection", "name": "Prompt Injection Scanner", "category": "security", "description": "Detect suspicious prompt-injection patterns in external inputs.", "required_permission": "policy_read", "risk_level": "LOW"},
    {"tool_id": "policy.classify", "name": "Action Risk Classifier", "category": "security", "description": "Compute authoritative server-side risk level for any action.", "required_permission": "policy_read", "risk_level": "LOW"},
    {"tool_id": "memory.read", "name": "Scoped Memory Retrieval", "category": "memory", "description": "Retrieve user-isolated relevant memories.", "required_permission": "memory_read", "risk_level": "LOW"},
    {"tool_id": "memory.write", "name": "Memory Persistence", "category": "memory", "description": "Persist episodic or approved long-term memories.", "required_permission": "memory_write", "risk_level": "LOW"},
    {"tool_id": "web.search", "name": "Web Research Adapter", "category": "research", "description": "Source-cited web retrieval (requires external search API key).", "required_permission": "network_read", "risk_level": "LOW"},
    {"tool_id": "workflow.dispatch", "name": "Workflow Subtask Dispatcher", "category": "orchestration", "description": "Dispatch DAG subtasks to authorized agents.", "required_permission": "orchestrate", "risk_level": "LOW"},
    {"tool_id": "workflow.checkpoint", "name": "Workflow Checkpoint Writer", "category": "orchestration", "description": "Persist workflow checkpoint for crash recovery & replay.", "required_permission": "orchestrate", "risk_level": "LOW"},
]


class ToolIntegrationService:
    def __init__(self) -> None:
        self._handlers: dict[str, Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]] = {}

    async def seed_defaults(self, session: AsyncSession) -> int:
        created = 0
        for item in DEFAULT_TOOLS:
            existing = (
                await session.execute(
                    select(ToolDefinitionRow).where(ToolDefinitionRow.tool_id == item["tool_id"])
                )
            ).scalar_one_or_none()
            if existing is None:
                session.add(
                    ToolDefinitionRow(
                        tool_id=item["tool_id"],
                        name=item["name"],
                        category=item["category"],
                        description=item["description"],
                        required_permission=item["required_permission"],
                        risk_level=item["risk_level"],
                        is_enabled=True,
                    )
                )
                created += 1
        await session.flush()
        return created

    async def list_tools(self, session: AsyncSession) -> list[ToolDefinitionRow]:
        return list((await session.execute(select(ToolDefinitionRow).order_by(ToolDefinitionRow.category, ToolDefinitionRow.tool_id))).scalars().all())

    async def record_execution(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        agent_code: str,
        tool_id: str,
        status: str,
        inputs: dict[str, Any],
        output_summary: dict[str, Any],
        duration_ms: int,
        workflow_id: str | None = None,
        subtask_id: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        untrusted_output: bool = True,
    ) -> ToolExecutionRow:
        row = ToolExecutionRow(
            workflow_id=workflow_id,
            subtask_id=subtask_id,
            user_id=user_id,
            agent_code=agent_code,
            tool_id=tool_id,
            status=status,
            sanitized_input_json=redact_sensitive(inputs),
            output_summary_json=redact_sensitive(output_summary),
            untrusted_output_flag=untrusted_output,
            duration_ms=duration_ms,
            error_code=error_code,
            error_message=error_message,
            correlation_id=correlation_id_ctx.get(),
        )
        session.add(row)
        await session.flush()
        return row

    async def dispatch_checked(
        self,
        session: AsyncSession,
        *,
        guard: ToolPermissionGuard,
        agent_code: AgentCode,
        tool_id: str,
        user_id: str,
        inputs: dict[str, Any],
        workflow_id: str | None = None,
        subtask_id: str | None = None,
        executor: Callable[[], Awaitable[dict[str, Any]]],
    ) -> dict[str, Any]:
        """Enforce agent-to-tool allowlist, risk level, and audit every invocation."""
        t0 = time.monotonic()
        guard.assert_allowed(agent_code, tool_id)
        if classify_action_risk(tool_id) == RiskLevel.HIGH and not inputs.get("_human_approved"):
            raise OrchestraError(
                ErrorCode.APPROVAL_REQUIRED,
                f"Tool '{tool_id}' is HIGH risk and cannot run without explicit human approval.",
                status_code=403,
            )
        try:
            result = await executor()
            await self.record_execution(
                session,
                user_id=user_id,
                agent_code=agent_code.value,
                tool_id=tool_id,
                status="completed",
                inputs=inputs,
                output_summary={"keys": list(result.keys())[:20]} if isinstance(result, dict) else {"type": type(result).__name__},
                duration_ms=int((time.monotonic() - t0) * 1000),
                workflow_id=workflow_id,
                subtask_id=subtask_id,
            )
            return result
        except Exception as exc:
            await self.record_execution(
                session,
                user_id=user_id,
                agent_code=agent_code.value,
                tool_id=tool_id,
                status="failed",
                inputs=inputs,
                output_summary={},
                duration_ms=int((time.monotonic() - t0) * 1000),
                workflow_id=workflow_id,
                subtask_id=subtask_id,
                error_code=getattr(exc, "code", type(exc).__name__),
                error_message=str(exc),
            )
            raise

    async def list_executions(self, session: AsyncSession, user_id: str, limit: int = 100) -> list[ToolExecutionRow]:
        stmt = (
            select(ToolExecutionRow)
            .where(ToolExecutionRow.user_id == user_id)
            .order_by(desc(ToolExecutionRow.created_at))
            .limit(limit)
        )
        return list((await session.execute(stmt)).scalars().all())
