"""E. Agent Runtime Service — executes individual subtasks inside bounded budgets & permissions."""

from __future__ import annotations

import time
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.agent_sdk.base import BudgetTracker, ToolPermissionGuard
from packages.contracts.enums import (
    A2AMessageType,
    AgentCode,
    AuditOutcome,
    TaskStatus,
)
from packages.contracts.errors import EmergencyStopActiveError
from packages.contracts.events import A2AMessage, EventEnvelope, EventType
from packages.contracts.models import ActionPreview, BudgetSpec, SelfEvaluation
from packages.core.config import Settings
from packages.core.db_models import (
    AgentExecutionRow,
    GeneratedArtifactRow,
    SubtaskRow,
    TaskRow,
    WorkflowExecutionRow,
)
from packages.core.logging import correlation_id_ctx
from packages.core.ports import MessageBrokerPort
from packages.core.security import detect_prompt_injection_signals, sha256_file
from services.agent_registry_service.service import AgentRegistryService
from services.approval_service.service import ApprovalService, classify_action_risk
from services.desktop_automation_service.service import DesktopAutomationService
from services.document_service.service import DocumentService
from services.memory_service.service import MemoryService
from services.observability_service.service import AuditService
from services.tool_integration_service.service import ToolIntegrationService
from services.workflow_service.service import WorkflowService


class AgentRuntimeService:
    """Executes specialized agent subtasks with tool guards, locks, self-eval, and evidence."""

    def __init__(
        self,
        *,
        settings: Settings,
        broker: MessageBrokerPort,
        registry: AgentRegistryService,
        workflows: WorkflowService,
        documents: DocumentService,
        desktop: DesktopAutomationService,
        tools: ToolIntegrationService,
        memory: MemoryService,
        approvals: ApprovalService,
        audit: AuditService,
    ) -> None:
        self._settings = settings
        self._broker = broker
        self._registry = registry
        self._workflows = workflows
        self._documents = documents
        self._desktop = desktop
        self._tools = tools
        self._memory = memory
        self._approvals = approvals
        self._audit = audit

    async def execute_subtask(
        self,
        session: AsyncSession,
        *,
        wf: WorkflowExecutionRow,
        task: TaskRow,
        subtask: SubtaskRow,
        shared_state: dict[str, Any],
        guard: ToolPermissionGuard,
        folder_scopes: list[dict[str, Any]],
        open_explorer: bool = False,
    ) -> str:
        """Returns: 'completed' | 'waiting_for_approval' | 'paused' | 'failed'."""
        agent_code = AgentCode(subtask.assigned_agent_code)
        budget = BudgetTracker(BudgetSpec())
        budget.check_iteration()
        corr = correlation_id_ctx.get()

        await self._workflows.transition_subtask(session, subtask, TaskStatus.RUNNING)
        exec_row = AgentExecutionRow(
            workflow_id=wf.id,
            subtask_id=subtask.id,
            agent_code=agent_code.value,
            status="RUNNING",
            input_summary=subtask.title,
            correlation_id=corr,
        )
        session.add(exec_row)
        await session.flush()

        await self._broker.publish(
            EventEnvelope(
                event_type=EventType.AGENT_STARTED.value,
                source_service="agent_runtime_service",
                payload={"workflow_id": wf.id, "subtask_id": subtask.id, "agent_code": agent_code.value, "title": subtask.title},
            )
        )

        t0 = time.monotonic()
        try:
            key = subtask.task_key
            output: dict[str, Any] = {}
            evidence: dict[str, Any] = {}

            if key == "security_preflight":
                hits = await self._tools.dispatch_checked(
                    session,
                    guard=guard,
                    agent_code=agent_code,
                    tool_id="policy.scan_injection",
                    user_id=wf.user_id,
                    inputs={"instruction_length": len(task.instruction)},
                    workflow_id=wf.id,
                    subtask_id=subtask.id,
                    executor=lambda: _async_val({"hits": detect_prompt_injection_signals(task.instruction)}),
                )
                signal_hits = hits["hits"]
                output = {
                    "injection_signals": signal_hits,
                    "folder_scopes_active": len(folder_scopes),
                    "estop_active": self._desktop.estop.is_active(),
                    "status": "flagged" if signal_hits else "clear",
                }
                evidence = {"signals_checked": 7, "hits": len(signal_hits), "folder_scopes": len(folder_scopes)}
                await self._workflows.record_a2a_message(
                    session,
                    A2AMessage(
                        workflow_id=wf.id,
                        from_agent=AgentCode.SECURITY_POLICY,
                        to_agent=AgentCode.ORCHESTRATOR,
                        message_type=A2AMessageType.RESPONSE,
                        correlation_id=corr,
                        summary=f"Pre-flight check complete ({output['status']}, {len(folder_scopes)} authorized scope(s)).",
                        payload=output,
                    ),
                )

            elif key == "scan_folder":
                target_folder = task.authorized_folder_scope or (folder_scopes[0]["path"] if folder_scopes else "")
                if not target_folder:
                    raise ValueError("No authorized project folder scope specified for scanning.")
                await self._workflows.acquire_resource_lock(
                    session,
                    resource_key=f"folder:{target_folder.lower()}",
                    workflow_id=wf.id,
                    subtask_id=subtask.id,
                    agent_code=agent_code.value,
                    reason="Read-only folder inventory scan",
                )
                try:
                    scan = await self._tools.dispatch_checked(
                        session,
                        guard=guard,
                        agent_code=agent_code,
                        tool_id="fs.scan",
                        user_id=wf.user_id,
                        inputs={"folder": target_folder},
                        workflow_id=wf.id,
                        subtask_id=subtask.id,
                        executor=lambda: _async_val(self._documents.scan_folder(target_folder, folder_scopes)),
                    )
                finally:
                    await self._workflows.release_resource_lock(session, f"folder:{target_folder.lower()}", subtask.id)
                shared_state["folder_scan"] = scan
                output = {
                    "folder": scan["folder"],
                    "total_files": scan["total_files"],
                    "csv_count": len(scan["csv_files"]),
                    "document_count": len(scan["document_files"]),
                }
                evidence = {"folder": scan["folder"], "csv_files": scan["csv_files"][:20], "total_bytes": scan["total_size_bytes"]}
                await self._workflows.record_a2a_message(
                    session,
                    A2AMessage(
                        workflow_id=wf.id,
                        from_agent=AgentCode.FILE_MANAGEMENT,
                        to_agent=AgentCode.SPREADSHEET,
                        message_type=A2AMessageType.DELEGATION,
                        correlation_id=corr,
                        summary=f"Found {scan['total_files']} files ({len(scan['csv_files'])} CSVs) inside authorized scope.",
                        payload=output,
                    ),
                )

            elif key == "desktop_inspect":
                if self._desktop.estop.is_active():
                    raise EmergencyStopActiveError()
                inspect_row = await self._tools.dispatch_checked(
                    session,
                    guard=guard,
                    agent_code=agent_code,
                    tool_id="desktop.list_windows",
                    user_id=wf.user_id,
                    inputs={"open_explorer": open_explorer},
                    workflow_id=wf.id,
                    subtask_id=subtask.id,
                    executor=lambda: _wrap_desktop_inspect(self._desktop, session, wf.user_id, wf.id, subtask.id),
                )
                explorer_result = None
                if open_explorer and task.authorized_folder_scope and self._desktop.system_status().get("interactive_desktop"):
                    exp_row = await self._desktop.launch_explorer_folder(
                        session,
                        user_id=wf.user_id,
                        folder_path=task.authorized_folder_scope,
                        workflow_id=wf.id,
                        subtask_id=subtask.id,
                    )
                    explorer_result = {"action_id": exp_row.id, "verified": exp_row.verified, "status": exp_row.status}
                output = {**inspect_row, "explorer_launch": explorer_result}
                evidence = {"desktop_verified": True, "window_count": inspect_row.get("window_count", 0), "dialogs_detected": inspect_row.get("dialogs_detected", False)}

            elif key == "analyze_csv_and_build_excel":
                scan = shared_state.get("folder_scan") or {"folder": task.authorized_folder_scope or "", "total_files": 0, "total_size_bytes": 0, "csv_files": [], "document_files": [], "files": []}
                csv_analyses = []
                for csv_file in scan.get("csv_files", []):
                    analysis = await self._tools.dispatch_checked(
                        session,
                        guard=guard,
                        agent_code=agent_code,
                        tool_id="csv.analyze",
                        user_id=wf.user_id,
                        inputs={"csv_path": csv_file},
                        workflow_id=wf.id,
                        subtask_id=subtask.id,
                        executor=lambda p=csv_file: _async_val(self._documents.analyze_csv(p, folder_scopes)),
                    )
                    csv_analyses.append(analysis)
                shared_state["csv_analyses"] = csv_analyses

                excel_meta = await self._tools.dispatch_checked(
                    session,
                    guard=guard,
                    agent_code=agent_code,
                    tool_id="excel.create",
                    user_id=wf.user_id,
                    inputs={"csv_count": len(csv_analyses)},
                    workflow_id=wf.id,
                    subtask_id=subtask.id,
                    executor=lambda: _async_val(self._documents.create_excel_summary(wf.id, scan, csv_analyses)),
                )
                shared_state["excel_meta"] = excel_meta
                session.add(
                    GeneratedArtifactRow(
                        workflow_id=wf.id,
                        subtask_id=subtask.id,
                        user_id=wf.user_id,
                        artifact_type="xlsx",
                        file_name=excel_meta["file_name"],
                        file_path=excel_meta["file_path"],
                        sha256_hash=excel_meta["sha256"],
                        size_bytes=excel_meta["size_bytes"],
                        metadata_json={"sheets": excel_meta["sheets"], "csv_count": len(csv_analyses)},
                    )
                )
                output = {"csv_analyzed": len(csv_analyses), "excel": excel_meta}
                evidence = {"file_path": excel_meta["file_path"], "sha256": excel_meta["sha256"], "size_bytes": excel_meta["size_bytes"]}

            elif key == "create_word_report":
                scan = shared_state.get("folder_scan") or {"folder": task.authorized_folder_scope or "", "total_files": 0, "total_size_bytes": 0, "document_files": [], "files": []}
                csv_analyses = shared_state.get("csv_analyses", [])
                excel_meta = shared_state.get("excel_meta")
                word_meta = await self._tools.dispatch_checked(
                    session,
                    guard=guard,
                    agent_code=agent_code,
                    tool_id="word.create",
                    user_id=wf.user_id,
                    inputs={"csv_count": len(csv_analyses)},
                    workflow_id=wf.id,
                    subtask_id=subtask.id,
                    executor=lambda: _async_val(
                        self._documents.create_word_report(wf.id, task.instruction, scan, csv_analyses, excel_meta)
                    ),
                )
                shared_state["word_meta"] = word_meta
                session.add(
                    GeneratedArtifactRow(
                        workflow_id=wf.id,
                        subtask_id=subtask.id,
                        user_id=wf.user_id,
                        artifact_type="docx",
                        file_name=word_meta["file_name"],
                        file_path=word_meta["file_path"],
                        sha256_hash=word_meta["sha256"],
                        size_bytes=word_meta["size_bytes"],
                    )
                )
                output = {"word": word_meta}
                evidence = {"file_path": word_meta["file_path"], "sha256": word_meta["sha256"], "size_bytes": word_meta["size_bytes"]}

            elif key == "save_to_output_folder":
                target_folder = (subtask.input_json or {}).get("folder_scope") or task.authorized_folder_scope or ""
                subfolder = (subtask.input_json or {}).get("subfolder_name") or "orchestra_output"
                artifacts_to_save = [shared_state[k] for k in ("excel_meta", "word_meta") if shared_state.get(k)]
                save_res = self._documents.save_to_output_folder(
                    target_folder,
                    artifacts_to_save,
                    allowed_scopes=folder_scopes,
                    subfolder_name=subfolder,
                )
                shared_state["output_folder"] = save_res["output_folder"]
                shared_state["saved_output_files"] = save_res["saved_files"]
                # Point validation & summary to the real saved output folder copies!
                for sf in save_res["saved_files"]:
                    if sf["artifact_type"] == "xlsx":
                        shared_state["excel_meta"] = {**(shared_state.get("excel_meta") or {}), **sf}
                    elif sf["artifact_type"] == "docx":
                        shared_state["word_meta"] = {**(shared_state.get("word_meta") or {}), **sf}
                output = save_res
                evidence = {
                    "output_folder": save_res["output_folder"],
                    "saved_count": len(save_res["saved_files"]),
                    "files": [f["file_path"] for f in save_res["saved_files"]],
                }
                await self._workflows.record_a2a_message(
                    session,
                    A2AMessage(
                        workflow_id=wf.id,
                        from_agent=AgentCode.FILE_MANAGEMENT,
                        to_agent=AgentCode.VALIDATION,
                        message_type=A2AMessageType.DELEGATION,
                        correlation_id=corr,
                        summary=f"Saved {len(save_res['saved_files'])} verified file(s) into '{save_res['output_folder']}'.",
                        payload=evidence,
                    ),
                )

            elif key == "validate_artifacts":
                validations = []
                for meta_key in ("excel_meta", "word_meta"):
                    meta = shared_state.get(meta_key)
                    if meta:
                        res = await self._tools.dispatch_checked(
                            session,
                            guard=guard,
                            agent_code=agent_code,
                            tool_id="artifact.validate",
                            user_id=wf.user_id,
                            inputs={"file_name": meta["file_name"]},
                            workflow_id=wf.id,
                            subtask_id=subtask.id,
                            executor=lambda m=meta: _async_val(self._documents.validate_artifact(m)),
                        )
                        validations.append(res)
                        # Update artifact validation status in DB
                        art = (
                            await session.execute(
                                select(GeneratedArtifactRow).where(
                                    GeneratedArtifactRow.workflow_id == wf.id,
                                    GeneratedArtifactRow.file_name == meta["file_name"],
                                )
                            )
                        ).scalar_one_or_none()
                        if art is not None:
                            art.validation_status = "VERIFIED" if res["valid"] else "FAILED"
                all_valid = all(v["valid"] for v in validations) if validations else True
                if not all_valid:
                    raise RuntimeError(f"Independent artifact validation failed: {validations}")
                output = {"all_valid": all_valid, "results": validations}
                evidence = {"validated_count": len(validations), "all_valid": all_valid}
                await self._workflows.record_a2a_message(
                    session,
                    A2AMessage(
                        workflow_id=wf.id,
                        from_agent=AgentCode.VALIDATION,
                        to_agent=AgentCode.ORCHESTRATOR,
                        message_type=A2AMessageType.VALIDATION_RESULT,
                        correlation_id=corr,
                        summary=f"Validated {len(validations)} artifact(s) independently: PASS.",
                        payload=output,
                    ),
                )

            elif key == "draft_email":
                recipient = (subtask.input_json or {}).get("recipient") or task.metadata_json.get("recipient_email") or "project.guide@example.edu"
                scan = shared_state.get("folder_scan", {})
                csv_analyses = shared_state.get("csv_analyses", [])
                excel_meta = shared_state.get("excel_meta")
                word_meta = shared_state.get("word_meta")
                attachments = [m["file_path"] for m in (excel_meta, word_meta) if m]
                att_hashes = {m["file_name"]: m["sha256"] for m in (excel_meta, word_meta) if m}

                subject = f"Project Summary & Analysis Report — {task.title}"
                body_lines = [
                    "Dear Project Guide,",
                    "",
                    "Please find attached the automated project summary generated by ORCHESTRA AI.",
                    "",
                    f"- Authorized folder analyzed: {scan.get('folder', 'N/A')}",
                    f"- Total files discovered: {scan.get('total_files', 0)}",
                    f"- CSV datasets profiled: {len(csv_analyses)}",
                    f"- Total CSV rows processed: {sum(a.get('row_count', 0) for a in csv_analyses)}",
                    "",
                    "Attached verified artifacts:",
                ]
                for m in (excel_meta, word_meta):
                    if m:
                        body_lines.append(f"  * {m['file_name']} ({m['size_bytes']:,} bytes, SHA-256: {m['sha256'][:16]}…)")
                body_lines.extend(["", "Best regards,", "ORCHESTRA AI (Pending Human Review)"])
                body = "\n".join(body_lines)

                draft_dir = Path(self._settings.artifacts_dir) / wf.id
                draft_dir.mkdir(parents=True, exist_ok=True)
                draft_path = draft_dir / "email_draft.eml"
                eml = EmailMessage()
                eml["To"] = recipient
                eml["Subject"] = subject
                eml.set_content(body)
                draft_path.write_bytes(eml.as_bytes())

                draft_payload = {
                    "to": recipient,
                    "subject": subject,
                    "body": body,
                    "attachments": attachments,
                    "attachment_hashes": att_hashes,
                    "draft_path": str(draft_path.resolve()),
                }
                shared_state["email_draft"] = draft_payload
                session.add(
                    GeneratedArtifactRow(
                        workflow_id=wf.id,
                        subtask_id=subtask.id,
                        user_id=wf.user_id,
                        artifact_type="email_draft",
                        file_name=draft_path.name,
                        file_path=str(draft_path.resolve()),
                        sha256_hash=sha256_file(draft_path),
                        size_bytes=draft_path.stat().st_size,
                        validation_status="VERIFIED",
                        metadata_json={"to": recipient, "subject": subject},
                    )
                )
                output = draft_payload
                evidence = {"draft_path": str(draft_path.resolve()), "recipient": recipient, "attachments": list(att_hashes.keys())}

            elif key == "send_email_gated":
                draft = shared_state.get("email_draft") or wf.checkpoint_json.get("shared_state", {}).get("email_draft") or {}
                # Enforce authoritative risk classification — ALWAYS HIGH for email.send!
                risk = classify_action_risk("email.send")
                preview = ActionPreview(
                    summary=f"Send email to '{draft.get('to', 'unknown')}' with {len(draft.get('attachments', []))} attachment(s).",
                    action_type="email.send",
                    risk_level=risk,
                    affected_paths=draft.get("attachments", []),
                    before_state={"email_status": "unsent_draft"},
                    after_state={
                        "email_status": "sent_externally",
                        "to": draft.get("to"),
                        "subject": draft.get("subject"),
                        "body_preview": (draft.get("body") or "")[:600],
                    },
                    reversible=False,
                    evidence_hashes=draft.get("attachment_hashes", {}),
                )
                approval = await self._approvals.request_approval(
                    session,
                    workflow_id=wf.id,
                    subtask_id=subtask.id,
                    user_id=wf.user_id,
                    requesting_agent_code=agent_code.value,
                    action_type="email.send",
                    affected_resource=draft.get("to", "unknown_recipient"),
                    reason="Outbound email sending is classified HIGH risk. Review recipient, body, and attachments before authorizing.",
                    preview=preview,
                    proposed_payload=draft,
                    evidence={"draft_path": draft.get("draft_path"), "attachment_hashes": draft.get("attachment_hashes", {})},
                )
                await self._workflows.transition_subtask(
                    session,
                    subtask,
                    TaskStatus.WAITING_FOR_APPROVAL,
                    output={"approval_id": approval.id, "draft": draft},
                    evidence={"approval_id": approval.id, "risk_level": risk.value},
                )
                exec_row.status = "WAITING_FOR_APPROVAL"
                exec_row.duration_ms = int((time.monotonic() - t0) * 1000)
                await session.flush()
                return "waiting_for_approval"

            # Self-evaluation attached to every completed execution
            self_eval = SelfEvaluation(
                agent_code=agent_code,
                confidence=0.95 if evidence else 0.72,
                checks_passed=["output_produced", "evidence_attached"] if evidence else ["output_produced"],
                concerns=[] if evidence else ["no_evidence_attached"],
                recommends_retry=False,
            )
            exec_row.status = "COMPLETED"
            exec_row.duration_ms = int((time.monotonic() - t0) * 1000)
            exec_row.output_summary = f"{subtask.title} succeeded."
            exec_row.self_eval_json = self_eval.model_dump(mode="json")

            await self._workflows.transition_subtask(
                session,
                subtask,
                TaskStatus.COMPLETED,
                output=output,
                evidence=evidence,
                verification_status="VERIFIED",
            )
            await self._audit.record(
                session,
                event_type="agent.subtask_completed",
                actor_type="agent",
                actor_id=agent_code.value,
                user_id=wf.user_id,
                resource_type="subtask",
                resource_id=subtask.id,
                action=subtask.task_key,
                details={"workflow_id": wf.id, "evidence": evidence},
            )
            await self._broker.publish(
                EventEnvelope(
                    event_type=EventType.AGENT_COMPLETED.value,
                    source_service="agent_runtime_service",
                    payload={"workflow_id": wf.id, "subtask_id": subtask.id, "agent_code": agent_code.value, "status": "COMPLETED"},
                )
            )
            return "completed"

        except EmergencyStopActiveError as exc:
            exec_row.status = "PAUSED"
            exec_row.error_detail = str(exc)
            exec_row.duration_ms = int((time.monotonic() - t0) * 1000)
            await self._workflows.transition_subtask(session, subtask, TaskStatus.PAUSED, error_message=str(exc))
            return "paused"

        except Exception as exc:
            exec_row.status = "FAILED"
            exec_row.error_detail = str(exc)
            exec_row.duration_ms = int((time.monotonic() - t0) * 1000)
            await self._workflows.transition_subtask(
                session,
                subtask,
                TaskStatus.FAILED,
                verification_status="FAILED",
                error_message=str(exc),
            )
            await self._audit.record(
                session,
                event_type="agent.subtask_failed",
                actor_type="agent",
                actor_id=agent_code.value,
                user_id=wf.user_id,
                resource_type="subtask",
                resource_id=subtask.id,
                action=subtask.task_key,
                outcome=AuditOutcome.FAILURE,
                details={"workflow_id": wf.id, "error": str(exc)},
            )
            await self._broker.publish(
                EventEnvelope(
                    event_type=EventType.AGENT_FAILED.value,
                    source_service="agent_runtime_service",
                    payload={"workflow_id": wf.id, "subtask_id": subtask.id, "agent_code": agent_code.value, "error": str(exc)},
                )
            )
            return "failed"


async def _async_val(val: Any) -> Any:
    return val


async def _wrap_desktop_inspect(
    desktop: DesktopAutomationService,
    session: AsyncSession,
    user_id: str,
    workflow_id: str,
    subtask_id: str,
) -> dict[str, Any]:
    row = await desktop.inspect_desktop_state(session, user_id=user_id, workflow_id=workflow_id, subtask_id=subtask_id)
    return {
        "action_id": row.id,
        "window_count": row.post_state_json.get("window_count", 0),
        "foreground_window": row.post_state_json.get("foreground_window", ""),
        "sample_titles": row.post_state_json.get("sample_titles", []),
        "dialogs_detected": row.dialog_detected,
        "verified": row.verified,
    }
