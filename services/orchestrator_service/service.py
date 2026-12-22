"""D. Agent Orchestration Service — DAG scheduling, checkpointing, HITL resume, replay, memory save."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.agent_sdk.base import ToolPermissionGuard
from packages.contracts.enums import (
    ApprovalDecisionType,
    MemoryLayer,
    TaskStatus,
    TrustLevel,
)
from packages.contracts.errors import CredentialsRequiredError
from packages.contracts.events import EventEnvelope, EventType
from packages.core.db_models import (
    AuthorizedFolderScopeRow,
    SubtaskRow,
    TaskRow,
    WorkflowExecutionRow,
)
from packages.core.ports import MessageBrokerPort
from services.agent_registry_service.service import AgentRegistryService
from services.agent_runtime_service.service import AgentRuntimeService
from services.approval_service.service import ApprovalService
from services.memory_service.service import MemoryService
from services.task_planning_service.service import TaskPlanningService
from services.workflow_service.service import WorkflowService


class OrchestratorService:
    def __init__(
        self,
        *,
        broker: MessageBrokerPort,
        registry: AgentRegistryService,
        planner: TaskPlanningService,
        workflows: WorkflowService,
        runtime: AgentRuntimeService,
        memory: MemoryService,
        approvals: ApprovalService,
    ) -> None:
        self._broker = broker
        self._registry = registry
        self._planner = planner
        self._workflows = workflows
        self._runtime = runtime
        self._memory = memory
        self._approvals = approvals

    async def submit_and_execute(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        title: str,
        instruction: str,
        authorized_folder_scope: str | None = None,
        recipient_email: str | None = None,
        open_explorer: bool = False,
        idempotency_key: str | None = None,
        replayed_from_workflow_id: str | None = None,
    ) -> WorkflowExecutionRow:
        task, wf = await self._workflows.create_task_and_workflow(
            session,
            user_id=user_id,
            title=title,
            instruction=instruction,
            authorized_folder_scope=authorized_folder_scope,
            idempotency_key=idempotency_key,
            metadata={"recipient_email": recipient_email or "", "open_explorer": open_explorer},
            replayed_from_workflow_id=replayed_from_workflow_id,
        )

        # PLANNING
        await self._workflows.transition_workflow(session, wf.id, TaskStatus.PLANNING, reason="Generating execution DAG")
        memories = await self._memory.search(session, user_id=user_id, query=instruction, limit=3)
        memory_ctx = "\n".join(m["content"] for m in memories)

        plan = await self._planner.create_plan(
            instruction,
            folder_scope=authorized_folder_scope,
            recipient_email=recipient_email,
            memory_context=memory_ctx,
            include_desktop_open=True,
        )
        wf.plan_json = plan.model_dump(mode="json")
        wf.plan_version = plan.plan_version

        for node in plan.nodes:
            session.add(
                SubtaskRow(
                    workflow_id=wf.id,
                    task_key=node.task_key,
                    title=node.title,
                    assigned_agent_code=node.assigned_agent.value,
                    depends_on_json=node.depends_on,
                    parallel_group=node.parallel_group,
                    status=TaskStatus.READY.value,
                    risk_level=node.risk_level.value,
                    input_json=node.params,
                )
            )
        await session.flush()

        await self._workflows.transition_workflow(
            session,
            wf.id,
            TaskStatus.READY,
            reason=f"DAG ready ({len(plan.nodes)} subtasks, planner={plan.planner_mode})",
        )
        await self._broker.publish(
            EventEnvelope(
                event_type=EventType.WORKFLOW_GRAPH_UPDATED.value,
                source_service="orchestrator_service",
                payload={"workflow_id": wf.id, "node_count": len(plan.nodes)},
            )
        )
        return await self.run_until_wait_or_done(session, wf.id, open_explorer=open_explorer)

    async def run_until_wait_or_done(
        self,
        session: AsyncSession,
        workflow_id: str,
        *,
        open_explorer: bool | None = None,
    ) -> WorkflowExecutionRow:
        wf = await session.get(WorkflowExecutionRow, workflow_id)
        if wf is None:
            raise KeyError(f"Workflow '{workflow_id}' not found.")
        task = await session.get(TaskRow, wf.task_id)
        if task is None:
            raise KeyError(f"Task '{wf.task_id}' not found.")
        if open_explorer is None:
            open_explorer = bool(task.metadata_json.get("open_explorer", False))

        if TaskStatus(wf.status) in (TaskStatus.READY, TaskStatus.PAUSED, TaskStatus.WAITING_FOR_APPROVAL):
            await self._workflows.transition_workflow(session, wf.id, TaskStatus.RUNNING, reason="Executing DAG stages")

        allowed_map = await self._registry.get_allowed_tools_map(session)
        guard = ToolPermissionGuard(allowed_map)
        scope_rows = (
            await session.execute(
                select(AuthorizedFolderScopeRow).where(
                    AuthorizedFolderScopeRow.user_id == wf.user_id,
                    AuthorizedFolderScopeRow.revoked_at.is_(None),
                )
            )
        ).scalars().all()
        folder_scopes = [
            {
                "path": r.path,
                "allow_read": r.allow_read,
                "allow_write": r.allow_write,
                "allow_move": r.allow_move,
                "allow_delete": r.allow_delete,
                "revoked_at": r.revoked_at,
            }
            for r in scope_rows
        ]

        shared_state: dict[str, Any] = dict((wf.checkpoint_json or {}).get("shared_state", {}))
        logs: list[dict[str, Any]] = list((wf.checkpoint_json or {}).get("logs", []))

        def _append_log(level: str, agent: str, message: str) -> None:
            logs.append({"ts": datetime.now(UTC).isoformat(), "level": level, "agent": agent, "message": message})

        # Dependency-aware continuous autonomous execution loop
        subtasks = (
            await session.execute(
                select(SubtaskRow)
                .where(SubtaskRow.workflow_id == wf.id)
                .order_by(SubtaskRow.parallel_group.asc(), SubtaskRow.task_key.asc())
            )
        ).scalars().all()
        total_steps = max(1, len(subtasks))
        done_keys = {
            st.task_key
            for st in subtasks
            if st.status in (TaskStatus.COMPLETED.value, TaskStatus.CANCELLED.value)
        }

        async def _emit_progress(active_agent: str, current_action: str, status_str: str) -> None:
            verified_done = sum(1 for s in subtasks if s.status == TaskStatus.COMPLETED.value and s.verification_status == "VERIFIED")
            pct = int(round((verified_done / total_steps) * 100))
            await self._broker.publish(
                EventEnvelope(
                    event_type="workflow.progress",
                    source_service="orchestrator_service",
                    payload={
                        "workflow_id": wf.id,
                        "status": status_str,
                        "goal": task.instruction,
                        "progress_pct": pct,
                        "active_agent": active_agent,
                        "current_action": current_action,
                        "completed_count": sum(1 for s in subtasks if s.status == TaskStatus.COMPLETED.value),
                        "pending_count": sum(1 for s in subtasks if s.status in (TaskStatus.READY.value, TaskStatus.CREATED.value)),
                        "failed_count": sum(1 for s in subtasks if s.status == TaskStatus.FAILED.value),
                        "total_count": total_steps,
                    },
                )
            )

        for st in subtasks:
            # Cooperative pause / cancel check before every step
            await session.refresh(wf)
            if wf.status in (TaskStatus.PAUSED.value, TaskStatus.CANCELLED.value):
                _append_log("info", "orchestrator", f"Execution halted cooperatively (status={wf.status}).")
                wf.checkpoint_json = {"shared_state": _compact_state(shared_state), "logs": logs[-80:]}
                await session.flush()
                return wf

            if st.status in (TaskStatus.COMPLETED.value, TaskStatus.CANCELLED.value):
                continue
            deps = set(st.depends_on_json or [])
            if not deps.issubset(done_keys):
                msg = f"Unmet dependencies for subtask '{st.task_key}': {sorted(deps - done_keys)}"
                _append_log("error", "orchestrator", msg)
                await self._workflows.transition_workflow(session, wf.id, TaskStatus.FAILED, reason=msg, checkpoint={"shared_state": _compact_state(shared_state), "logs": logs[-80:]})
                return wf

            _append_log("info", st.assigned_agent_code, f"Starting step: {st.title}")
            await _emit_progress(st.assigned_agent_code, st.title, TaskStatus.RUNNING.value)

            # Retry & recovery loop within configured limits
            outcome = "failed"
            while True:
                outcome = await self._runtime.execute_subtask(
                    session,
                    wf=wf,
                    task=task,
                    subtask=st,
                    shared_state=shared_state,
                    guard=guard,
                    folder_scopes=folder_scopes,
                    open_explorer=open_explorer,
                )
                if outcome == "failed" and st.attempt_count < st.max_attempts:
                    _append_log("warn", st.assigned_agent_code, f"Step '{st.title}' failed (attempt {st.attempt_count}/{st.max_attempts}): {st.error_message}. Retrying…")
                    await self._workflows.transition_subtask(session, st, TaskStatus.RETRYING, error_message=st.error_message)
                    continue
                break

            # Checkpoint after every single step so restarts never repeat verified completed work!
            wf.checkpoint_json = {
                "last_completed_key": st.task_key if outcome == "completed" else None,
                "active_agent": st.assigned_agent_code,
                "current_action": st.title,
                "shared_state": _compact_state(shared_state),
                "logs": logs[-80:],
            }
            await session.flush()

            if outcome == "waiting_for_approval":
                _append_log("warn", st.assigned_agent_code, f"Paused for mandatory human approval on '{st.title}'.")
                await self._workflows.transition_workflow(
                    session,
                    wf.id,
                    TaskStatus.WAITING_FOR_APPROVAL,
                    reason=f"Subtask '{st.task_key}' requires human approval.",
                    checkpoint={"paused_subtask_key": st.task_key, "shared_state": _compact_state(shared_state), "logs": logs[-80:]},
                )
                await _emit_progress(st.assigned_agent_code, f"Waiting approval: {st.title}", TaskStatus.WAITING_FOR_APPROVAL.value)
                return wf

            if outcome == "paused":
                _append_log("warn", "desktop", "Paused because Emergency Stop (E-STOP) is active.")
                await self._workflows.transition_workflow(
                    session,
                    wf.id,
                    TaskStatus.PAUSED,
                    reason=f"Subtask '{st.task_key}' paused (E-STOP active).",
                    checkpoint={"paused_subtask_key": st.task_key, "shared_state": _compact_state(shared_state), "logs": logs[-80:]},
                )
                await _emit_progress("desktop", "Paused (E-STOP)", TaskStatus.PAUSED.value)
                return wf

            if outcome == "failed":
                _append_log("error", st.assigned_agent_code, f"Step '{st.title}' failed permanently: {st.error_message}")
                await self._workflows.transition_workflow(
                    session,
                    wf.id,
                    TaskStatus.FAILED,
                    reason=f"Subtask '{st.task_key}' failed: {st.error_message}",
                    error={"subtask": st.task_key, "message": st.error_message},
                    checkpoint={"shared_state": _compact_state(shared_state), "logs": logs[-80:]},
                )
                await _emit_progress(st.assigned_agent_code, f"Failed: {st.title}", TaskStatus.FAILED.value)
                return wf

            _append_log("success", st.assigned_agent_code, f"Verified complete: {st.title}")
            done_keys.add(st.task_key)
            await _emit_progress(st.assigned_agent_code, f"Verified: {st.title}", TaskStatus.RUNNING.value)

        wf.checkpoint_json = {"shared_state": _compact_state(shared_state), "logs": logs[-80:]}
        final = await self._finalize_completed(session, wf, task, shared_state)
        await _emit_progress("orchestrator", "All steps completed & verified", TaskStatus.COMPLETED.value)
        return final

    async def skip_next_subtask(self, session: AsyncSession, workflow_id: str) -> dict[str, Any]:
        """Skip the next non-completed subtask (used by UI button or voice 'skip this step')."""
        subtasks = (
            await session.execute(
                select(SubtaskRow)
                .where(SubtaskRow.workflow_id == workflow_id)
                .order_by(SubtaskRow.parallel_group.asc(), SubtaskRow.task_key.asc())
            )
        ).scalars().all()
        target = next(
            (s for s in subtasks if s.status not in (TaskStatus.COMPLETED.value, TaskStatus.CANCELLED.value)),
            None,
        )
        if target is None:
            return {"skipped": False, "message": "No pending step left to skip."}
        await self._workflows.transition_subtask(
            session,
            target,
            TaskStatus.CANCELLED,
            verification_status="SKIPPED_BY_USER",
            output={"skipped": True},
        )
        return {"skipped": True, "task_key": target.task_key, "title": target.title}

    async def get_live_state(self, session: AsyncSession, workflow_id: str) -> dict[str, Any]:
        wf = await session.get(WorkflowExecutionRow, workflow_id)
        if wf is None:
            raise KeyError(f"Workflow '{workflow_id}' not found.")
        task = await session.get(TaskRow, wf.task_id)
        subtasks = (
            await session.execute(
                select(SubtaskRow)
                .where(SubtaskRow.workflow_id == workflow_id)
                .order_by(SubtaskRow.parallel_group.asc(), SubtaskRow.task_key.asc())
            )
        ).scalars().all()
        total = max(1, len(subtasks))
        completed = [s for s in subtasks if s.status == TaskStatus.COMPLETED.value]
        verified = [s for s in completed if s.verification_status == "VERIFIED"]
        failed = [s for s in subtasks if s.status == TaskStatus.FAILED.value]
        pending = [s for s in subtasks if s.status in (TaskStatus.READY.value, TaskStatus.CREATED.value)]
        active = next((s for s in subtasks if s.status == TaskStatus.RUNNING.value), None)
        waiting = next((s for s in subtasks if s.status == TaskStatus.WAITING_FOR_APPROVAL.value), None)
        return {
            "workflow_id": wf.id,
            "goal": task.instruction if task else "",
            "title": task.title if task else "",
            "status": wf.status,
            "progress_pct": int(round((len(verified) / total) * 100)),
            "active_agent": (active or waiting).assigned_agent_code if (active or waiting) else (wf.checkpoint_json or {}).get("active_agent", "orchestrator"),
            "current_action": (active or waiting).title if (active or waiting) else (wf.checkpoint_json or {}).get("current_action", wf.status),
            "counts": {
                "total": len(subtasks),
                "completed": len(completed),
                "verified": len(verified),
                "pending": len(pending),
                "failed": len(failed),
            },
            "steps": [
                {
                    "task_key": s.task_key,
                    "title": s.title,
                    "agent": s.assigned_agent_code,
                    "status": s.status,
                    "verification_status": s.verification_status,
                    "risk_level": s.risk_level,
                    "attempts": s.attempt_count,
                    "error_message": s.error_message,
                    "evidence": s.evidence_json,
                }
                for s in subtasks
            ],
            "logs": (wf.checkpoint_json or {}).get("logs", []),
            "summary": wf.summary_json,
            "output_folder": (wf.checkpoint_json or {}).get("shared_state", {}).get("output_folder"),
        }

    async def resume_after_approval(
        self,
        session: AsyncSession,
        *,
        approval_id: str,
        decided_by: str,
        decision: ApprovalDecisionType,
        comment: str = "",
        modified_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        req, dec = await self._approvals.decide(
            session,
            approval_id=approval_id,
            decided_by=decided_by,
            decision=decision,
            comment=comment,
            modified_payload=modified_payload,
        )
        wf = await session.get(WorkflowExecutionRow, req.workflow_id)
        st = await session.get(SubtaskRow, req.subtask_id)
        task = await session.get(TaskRow, wf.task_id) if wf else None
        if wf is None or st is None or task is None:
            return {"approval_id": req.id, "decision": dec.decision}

        if decision == ApprovalDecisionType.REJECTED:
            await self._workflows.transition_subtask(
                session,
                st,
                TaskStatus.CANCELLED,
                output={"decision": "REJECTED", "comment": comment},
                verification_status="REJECTED_BY_HUMAN",
            )
            await self._workflows.transition_workflow(
                session,
                wf.id,
                TaskStatus.RUNNING,
                actor=f"user:{decided_by}",
                reason="Human rejected outbound action; recording safe completion without sending.",
            )
            shared_state = dict((wf.checkpoint_json or {}).get("shared_state", {}))
            shared_state["email_send_result"] = {"sent": False, "reason": "Rejected by human operator", "comment": comment}
            await self._finalize_completed(session, wf, task, shared_state)
            return {"approval_id": req.id, "decision": dec.decision, "workflow_status": wf.status, "email_sent": False}

        # APPROVED or MODIFIED
        await self._workflows.transition_workflow(
            session,
            wf.id,
            TaskStatus.RUNNING,
            actor=f"user:{decided_by}",
            reason=f"Human {decision.value} approval '{req.id}'.",
        )
        await self._workflows.transition_subtask(session, st, TaskStatus.RUNNING)
        payload = modified_payload or req.proposed_payload_json

        try:
            send_result = self._approvals.send_email_smtp(payload)
            await self._workflows.transition_subtask(
                session,
                st,
                TaskStatus.COMPLETED,
                output=send_result,
                evidence={"sent": True, "to": payload.get("to"), "decision": decision.value},
                verification_status="VERIFIED",
            )
            shared_state = dict((wf.checkpoint_json or {}).get("shared_state", {}))
            shared_state["email_send_result"] = send_result
            await self._finalize_completed(session, wf, task, shared_state)
            return {"approval_id": req.id, "decision": dec.decision, "workflow_status": wf.status, "email_sent": True}
        except CredentialsRequiredError as exc:
            # NEVER fake a sent email! Report explicit unconfigured SMTP status honestly.
            await self._workflows.transition_subtask(
                session,
                st,
                TaskStatus.COMPLETED,
                output={"sent": False, "status": "SMTP_NOT_CONFIGURED", "message": exc.message, "draft_path": payload.get("draft_path")},
                evidence={"approved_by": decided_by, "smtp_configured": False, "draft_preserved": True},
                verification_status="APPROVED_DRAFT_ONLY",
            )
            shared_state = dict((wf.checkpoint_json or {}).get("shared_state", {}))
            shared_state["email_send_result"] = {
                "sent": False,
                "status": "SMTP_NOT_CONFIGURED",
                "message": exc.message,
                "draft_path": payload.get("draft_path"),
            }
            await self._finalize_completed(session, wf, task, shared_state)
            return {
                "approval_id": req.id,
                "decision": dec.decision,
                "workflow_status": wf.status,
                "email_sent": False,
                "note": exc.message,
            }

    async def _finalize_completed(
        self,
        session: AsyncSession,
        wf: WorkflowExecutionRow,
        task: TaskRow,
        shared_state: dict[str, Any],
    ) -> WorkflowExecutionRow:
        summary = {
            "title": task.title,
            "folder_scan": {
                k: shared_state.get("folder_scan", {}).get(k)
                for k in ("folder", "total_files", "total_size_bytes")
            }
            if shared_state.get("folder_scan")
            else None,
            "csv_count": len(shared_state.get("csv_analyses", [])),
            "output_folder": shared_state.get("output_folder"),
            "saved_output_files": shared_state.get("saved_output_files", []),
            "excel": shared_state.get("excel_meta"),
            "word": shared_state.get("word_meta"),
            "email_draft": {
                k: shared_state.get("email_draft", {}).get(k)
                for k in ("to", "subject", "draft_path")
            }
            if shared_state.get("email_draft")
            else None,
            "email_send_result": shared_state.get("email_send_result"),
        }
        wf.summary_json = summary
        await self._workflows.transition_workflow(
            session,
            wf.id,
            TaskStatus.COMPLETED,
            reason="All required workflow stages completed and verified.",
            checkpoint={
                "shared_state": _compact_state(shared_state),
                "logs": (wf.checkpoint_json or {}).get("logs", []),
                "active_agent": "orchestrator",
                "current_action": "All steps completed & verified",
            },
        )
        # Save concise episodic memory (no sensitive email body / raw file contents)
        await self._memory.upsert(
            session,
            user_id=wf.user_id,
            layer=MemoryLayer.EPISODIC,
            namespace="workflows",
            content=(
                f"Completed workflow '{task.title}': folder={task.authorized_folder_scope or 'none'}, "
                f"csv_count={summary['csv_count']}, artifacts={[k for k in ('excel', 'word') if summary.get(k)]}, "
                f"email_sent={bool((summary.get('email_send_result') or {}).get('sent'))}."
            ),
            source_type="workflow_outcome",
            provenance_ref=wf.id,
            trust_level=TrustLevel.SYSTEM_OBSERVED,
        )
        await self._broker.publish(
            EventEnvelope(
                event_type=EventType.WORKFLOW_COMPLETED.value,
                source_service="orchestrator_service",
                payload={"workflow_id": wf.id, "task_id": task.id, "summary": summary},
            )
        )
        return wf


def _compact_state(state: dict[str, Any]) -> dict[str, Any]:
    """Keep checkpoints compact and free of huge raw CSV sample rows."""
    compact = dict(state)
    if "csv_analyses" in compact:
        compact["csv_analyses"] = [
            {k: v for k, v in a.items() if k != "sample_rows"} for a in compact["csv_analyses"]
        ]
    return compact
