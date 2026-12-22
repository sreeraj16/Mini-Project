"""M. Workflow Execution Service — authoritative FSM, checkpoints, locks, replay, recovery."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.enums import TaskStatus, is_valid_transition
from packages.contracts.errors import InvalidStateTransitionError, ResourceConflictError
from packages.contracts.events import A2AMessage, EventEnvelope, EventType
from packages.core.db_models import (
    A2AMessageRow,
    ResourceLockRow,
    SubtaskRow,
    TaskRow,
    WorkflowExecutionRow,
    WorkflowReplayEventRow,
)
from packages.core.ports import MessageBrokerPort


class WorkflowService:
    def __init__(self, broker: MessageBrokerPort) -> None:
        self._broker = broker

    async def create_task_and_workflow(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        title: str,
        instruction: str,
        authorized_folder_scope: str | None = None,
        idempotency_key: str | None = None,
        metadata: dict[str, Any] | None = None,
        replayed_from_workflow_id: str | None = None,
    ) -> tuple[TaskRow, WorkflowExecutionRow]:
        if idempotency_key:
            existing_task = (
                await session.execute(select(TaskRow).where(TaskRow.idempotency_key == idempotency_key))
            ).scalar_one_or_none()
            if existing_task is not None:
                existing_wf = (
                    await session.execute(
                        select(WorkflowExecutionRow)
                        .where(WorkflowExecutionRow.task_id == existing_task.id)
                        .order_by(desc(WorkflowExecutionRow.created_at))
                        .limit(1)
                    )
                ).scalar_one()
                return existing_task, existing_wf

        task = TaskRow(
            user_id=user_id,
            title=title[:255],
            instruction=instruction,
            authorized_folder_scope=authorized_folder_scope,
            status=TaskStatus.CREATED.value,
            idempotency_key=idempotency_key,
            metadata_json=metadata or {},
        )
        session.add(task)
        await session.flush()

        wf = WorkflowExecutionRow(
            task_id=task.id,
            user_id=user_id,
            status=TaskStatus.CREATED.value,
            replayed_from_workflow_id=replayed_from_workflow_id,
        )
        session.add(wf)
        await session.flush()

        await self.append_replay_event(
            session,
            workflow_id=wf.id,
            event_type="workflow.created",
            actor=f"user:{user_id}",
            payload={"title": title, "instruction": instruction, "folder_scope": authorized_folder_scope},
        )
        await self._broker.publish(
            EventEnvelope(
                event_type=EventType.WORKFLOW_CREATED.value,
                source_service="workflow_service",
                idempotency_key=f"wf-created-{wf.id}",
                payload={"workflow_id": wf.id, "task_id": task.id, "user_id": user_id, "status": wf.status},
            )
        )
        return task, wf

    async def transition_workflow(
        self,
        session: AsyncSession,
        workflow_id: str,
        target: TaskStatus,
        *,
        actor: str = "orchestrator",
        reason: str = "",
        checkpoint: dict[str, Any] | None = None,
        error: dict[str, Any] | None = None,
    ) -> WorkflowExecutionRow:
        wf = await session.get(WorkflowExecutionRow, workflow_id)
        if wf is None:
            raise KeyError(f"Workflow '{workflow_id}' not found.")
        current = TaskStatus(wf.status)
        if current == target:
            return wf
        if not is_valid_transition(current, target):
            raise InvalidStateTransitionError(current.value, target.value, entity="workflow")

        now = datetime.now(UTC)
        wf.status = target.value
        wf.version += 1
        if target == TaskStatus.RUNNING and wf.started_at is None:
            wf.started_at = now
        if target in (TaskStatus.PAUSED, TaskStatus.WAITING_FOR_APPROVAL):
            wf.paused_at = now
        if target in (TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED):
            wf.completed_at = now
            if wf.started_at is not None:
                started = wf.started_at if wf.started_at.tzinfo else wf.started_at.replace(tzinfo=UTC)
                wf.duration_ms = max(0, int((now - started).total_seconds() * 1000))
        if checkpoint is not None:
            wf.checkpoint_json = checkpoint
        if error is not None:
            wf.error_json = error

        task = await session.get(TaskRow, wf.task_id)
        if task is not None:
            task.status = target.value
            if target in (TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED):
                task.completed_at = now

        await session.flush()
        await self.append_replay_event(
            session,
            workflow_id=wf.id,
            event_type="workflow.state_changed",
            actor=actor,
            payload={"from": current.value, "to": target.value, "reason": reason},
            checkpoint_ref=f"v{wf.version}" if checkpoint is not None else None,
        )
        await self._broker.publish(
            EventEnvelope(
                event_type=EventType.WORKFLOW_STATE_CHANGED.value,
                source_service="workflow_service",
                idempotency_key=f"wf-state-{wf.id}-{wf.version}",
                payload={
                    "workflow_id": wf.id,
                    "task_id": wf.task_id,
                    "previous_status": current.value,
                    "status": target.value,
                    "version": wf.version,
                    "reason": reason,
                },
            )
        )
        return wf

    async def transition_subtask(
        self,
        session: AsyncSession,
        subtask: SubtaskRow,
        target: TaskStatus,
        *,
        output: dict[str, Any] | None = None,
        evidence: dict[str, Any] | None = None,
        verification_status: str | None = None,
        error_message: str | None = None,
    ) -> SubtaskRow:
        current = TaskStatus(subtask.status)
        if current != target and not is_valid_transition(current, target):
            raise InvalidStateTransitionError(current.value, target.value, entity=f"subtask:{subtask.task_key}")
        now = datetime.now(UTC)
        subtask.status = target.value
        if target == TaskStatus.RUNNING:
            subtask.attempt_count += 1
            if subtask.started_at is None:
                subtask.started_at = now
        if target in (TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED):
            subtask.completed_at = now
        if output is not None:
            subtask.output_json = output
        if evidence is not None:
            subtask.evidence_json = evidence
        if verification_status is not None:
            subtask.verification_status = verification_status
        if error_message is not None:
            subtask.error_message = error_message
        await session.flush()

        await self._broker.publish(
            EventEnvelope(
                event_type=EventType.SUBTASK_UPDATED.value,
                source_service="workflow_service",
                payload={
                    "workflow_id": subtask.workflow_id,
                    "subtask_id": subtask.id,
                    "task_key": subtask.task_key,
                    "agent_code": subtask.assigned_agent_code,
                    "status": subtask.status,
                    "verification_status": subtask.verification_status,
                },
            )
        )
        return subtask

    async def append_replay_event(
        self,
        session: AsyncSession,
        *,
        workflow_id: str,
        event_type: str,
        actor: str,
        payload: dict[str, Any],
        checkpoint_ref: str | None = None,
    ) -> WorkflowReplayEventRow:
        max_seq = (
            await session.execute(
                select(func.coalesce(func.max(WorkflowReplayEventRow.seq_no), 0)).where(
                    WorkflowReplayEventRow.workflow_id == workflow_id
                )
            )
        ).scalar_one()
        row = WorkflowReplayEventRow(
            workflow_id=workflow_id,
            seq_no=int(max_seq) + 1,
            event_type=event_type,
            actor=actor,
            payload_json=payload,
            checkpoint_ref=checkpoint_ref,
        )
        session.add(row)
        await session.flush()
        return row

    async def record_a2a_message(self, session: AsyncSession, msg: A2AMessage) -> A2AMessageRow:
        row = A2AMessageRow(
            id=msg.message_id,
            workflow_id=msg.workflow_id,
            from_agent_code=msg.from_agent.value,
            to_agent_code=msg.to_agent.value,
            message_type=msg.message_type.value,
            correlation_id=msg.correlation_id,
            summary=msg.summary,
            payload_json=msg.payload,
            trust_level=msg.trust_level.value,
        )
        session.add(row)
        await session.flush()
        await self.append_replay_event(
            session,
            workflow_id=msg.workflow_id,
            event_type="a2a.message",
            actor=msg.from_agent.value,
            payload={"to": msg.to_agent.value, "type": msg.message_type.value, "summary": msg.summary},
        )
        await self._broker.publish(
            EventEnvelope(
                event_type=EventType.A2A_MESSAGE_SENT.value,
                source_service="workflow_service",
                payload=msg.model_dump(mode="json"),
            )
        )
        return row

    async def acquire_resource_lock(
        self,
        session: AsyncSession,
        *,
        resource_key: str,
        workflow_id: str,
        subtask_id: str,
        agent_code: str,
        ttl_seconds: int = 120,
        reason: str = "",
    ) -> ResourceLockRow:
        now = datetime.now(UTC)
        existing = await session.get(ResourceLockRow, resource_key)
        if existing is not None:
            exp = existing.expires_at if existing.expires_at.tzinfo else existing.expires_at.replace(tzinfo=UTC)
            if exp > now and existing.owner_subtask_id != subtask_id:
                raise ResourceConflictError(resource_key, f"{existing.owner_agent_code}:{existing.owner_subtask_id}")
            existing.owner_workflow_id = workflow_id
            existing.owner_subtask_id = subtask_id
            existing.owner_agent_code = agent_code
            existing.acquired_at = now
            existing.expires_at = now + timedelta(seconds=ttl_seconds)
            existing.reason = reason
            await session.flush()
            return existing
        lock = ResourceLockRow(
            resource_key=resource_key,
            owner_workflow_id=workflow_id,
            owner_subtask_id=subtask_id,
            owner_agent_code=agent_code,
            reason=reason,
            acquired_at=now,
            expires_at=now + timedelta(seconds=ttl_seconds),
        )
        session.add(lock)
        await session.flush()
        return lock

    async def release_resource_lock(self, session: AsyncSession, resource_key: str, subtask_id: str) -> None:
        existing = await session.get(ResourceLockRow, resource_key)
        if existing is not None and existing.owner_subtask_id == subtask_id:
            await session.delete(existing)
            await session.flush()

    async def recover_orphaned_workflows(self, session: AsyncSession) -> list[str]:
        """On startup, mark crashed RUNNING workflows as PAUSED so operators can safely resume."""
        stmt = select(WorkflowExecutionRow).where(WorkflowExecutionRow.status == TaskStatus.RUNNING.value)
        rows = (await session.execute(stmt)).scalars().all()
        recovered: list[str] = []
        for wf in rows:
            await self.transition_workflow(
                session,
                wf.id,
                TaskStatus.PAUSED,
                actor="recovery_daemon",
                reason="Process restarted while workflow was RUNNING; checkpoint preserved for safe resume.",
            )
            recovered.append(wf.id)
        return recovered

    async def get_workflow_graph(self, session: AsyncSession, workflow_id: str) -> dict[str, Any]:
        wf = await session.get(WorkflowExecutionRow, workflow_id)
        if wf is None:
            raise KeyError(f"Workflow '{workflow_id}' not found.")
        subtasks = (
            await session.execute(
                select(SubtaskRow)
                .where(SubtaskRow.workflow_id == workflow_id)
                .order_by(SubtaskRow.parallel_group, SubtaskRow.task_key)
            )
        ).scalars().all()
        nodes = [
            {
                "id": st.task_key,
                "subtask_id": st.id,
                "title": st.title,
                "agent": st.assigned_agent_code,
                "parallel_group": st.parallel_group,
                "status": st.status,
                "risk_level": st.risk_level,
                "verification_status": st.verification_status,
                "attempt_count": st.attempt_count,
                "depends_on": st.depends_on_json,
                "evidence": st.evidence_json,
                "error_message": st.error_message,
            }
            for st in subtasks
        ]
        edges = [
            {"from": dep, "to": st.task_key}
            for st in subtasks
            for dep in (st.depends_on_json or [])
        ]
        return {
            "workflow_id": wf.id,
            "status": wf.status,
            "plan_version": wf.plan_version,
            "nodes": nodes,
            "edges": edges,
        }

    async def get_replay_history(self, session: AsyncSession, workflow_id: str) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                select(WorkflowReplayEventRow)
                .where(WorkflowReplayEventRow.workflow_id == workflow_id)
                .order_by(WorkflowReplayEventRow.seq_no.asc())
            )
        ).scalars().all()
        return [
            {
                "id": r.id,
                "workflow_id": r.workflow_id,
                "seq_no": r.seq_no,
                "event_type": r.event_type,
                "actor": r.actor,
                "payload": r.payload_json,
                "checkpoint_ref": r.checkpoint_ref,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
