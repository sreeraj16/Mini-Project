"""L. Notification Service — persistent user alerts pushed over the event bus / WebSocket."""

from __future__ import annotations

from sqlalchemy import desc, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.enums import NotificationSeverity
from packages.contracts.events import EventEnvelope, EventType
from packages.core.db_models import NotificationRow
from packages.core.ports import MessageBrokerPort


class NotificationService:
    def __init__(self, broker: MessageBrokerPort) -> None:
        self._broker = broker

    async def create(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        title: str,
        message: str,
        severity: NotificationSeverity = NotificationSeverity.INFO,
        category: str = "system",
        action_url: str | None = None,
        related_entity_id: str | None = None,
    ) -> NotificationRow:
        row = NotificationRow(
            user_id=user_id,
            severity=severity.value,
            title=title[:200],
            message=message,
            category=category,
            action_url=action_url,
            related_entity_id=related_entity_id,
        )
        session.add(row)
        await session.flush()
        await self._broker.publish(
            EventEnvelope(
                event_type=EventType.NOTIFICATION_CREATED.value,
                source_service="notification_service",
                payload={
                    "id": row.id,
                    "user_id": user_id,
                    "severity": row.severity,
                    "title": row.title,
                    "message": row.message,
                    "category": row.category,
                    "action_url": row.action_url,
                    "related_entity_id": row.related_entity_id,
                },
            )
        )
        return row

    async def list_for_user(self, session: AsyncSession, user_id: str, limit: int = 50) -> list[NotificationRow]:
        stmt = (
            select(NotificationRow)
            .where(NotificationRow.user_id == user_id)
            .order_by(desc(NotificationRow.created_at))
            .limit(limit)
        )
        return list((await session.execute(stmt)).scalars().all())

    async def mark_read(self, session: AsyncSession, user_id: str, notification_id: str) -> bool:
        row = await session.get(NotificationRow, notification_id)
        if row is None or row.user_id != user_id:
            return False
        row.is_read = True
        await session.flush()
        return True

    async def mark_all_read(self, session: AsyncSession, user_id: str) -> None:
        await session.execute(
            update(NotificationRow)
            .where(NotificationRow.user_id == user_id, NotificationRow.is_read.is_(False))
            .values(is_read=True)
        )
        await session.flush()
