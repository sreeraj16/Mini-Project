"""J. Persistent Memory Service — 4-layer memory with user isolation, dedup, TTL, and semantic retrieval."""

from __future__ import annotations

import math
import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.enums import MemoryLayer, TrustLevel
from packages.core.db_models import MemoryRecordRow
from packages.core.security import sha256_text

_TOKEN_RE = re.compile(r"[a-z0-9_]+")


def _tokenize_counts(text: str) -> Counter[str]:
    return Counter(_TOKEN_RE.findall(text.lower()))


def _cosine_similarity(a: Counter[str], b: Counter[str]) -> float:
    if not a or not b:
        return 0.0
    common = set(a.keys()) & set(b.keys())
    if not common:
        return 0.0
    dot = sum(a[k] * b[k] for k in common)
    mag_a = math.sqrt(sum(v * v for v in a.values()))
    mag_b = math.sqrt(sum(v * v for v in b.values()))
    return dot / (mag_a * mag_b) if mag_a and mag_b else 0.0


class MemoryService:
    """User-isolated multi-layer memory backed by PostgreSQL/SQLite (with Qdrant adapter slot)."""

    async def upsert(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        layer: MemoryLayer,
        content: str,
        namespace: str = "default",
        source_type: str = "workflow_outcome",
        provenance_ref: str | None = None,
        trust_level: TrustLevel = TrustLevel.SYSTEM_OBSERVED,
        sensitive_flag: bool = False,
        ttl_hours: int | None = None,
    ) -> MemoryRecordRow:
        normalized = content.strip()
        content_hash = sha256_text(f"{layer.value}:{namespace}:{normalized.lower()}")

        # Deduplicate within user + layer + namespace
        existing = (
            await session.execute(
                select(MemoryRecordRow).where(
                    MemoryRecordRow.user_id == user_id,
                    MemoryRecordRow.layer == layer.value,
                    MemoryRecordRow.content_hash == content_hash,
                )
            )
        ).scalar_one_or_none()
        now = datetime.now(UTC)
        expires_at = (now + timedelta(hours=ttl_hours)) if ttl_hours else (
            now + timedelta(hours=24) if layer == MemoryLayer.SHORT_TERM else None
        )

        if existing is not None:
            existing.relevance_score = min(1.0, existing.relevance_score + 0.05)
            existing.updated_at = now
            if expires_at is not None:
                existing.expires_at = expires_at
            await session.flush()
            return existing

        row = MemoryRecordRow(
            user_id=user_id,
            layer=layer.value,
            namespace=namespace,
            content=normalized,
            content_hash=content_hash,
            source_type=source_type,
            provenance_ref=provenance_ref,
            trust_level=trust_level.value,
            sensitive_flag=sensitive_flag,
            expires_at=expires_at,
        )
        session.add(row)
        await session.flush()
        return row

    async def search(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        query: str,
        layer: MemoryLayer | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """Mandatory user_id isolation + expiration filtering + cosine relevance scoring."""
        stmt = select(MemoryRecordRow).where(MemoryRecordRow.user_id == user_id)
        if layer is not None:
            stmt = stmt.where(MemoryRecordRow.layer == layer.value)
        rows = (await session.execute(stmt)).scalars().all()
        now = datetime.now(UTC)
        q_vec = _tokenize_counts(query)

        scored: list[tuple[float, MemoryRecordRow]] = []
        for r in rows:
            if r.expires_at is not None:
                exp = r.expires_at if r.expires_at.tzinfo else r.expires_at.replace(tzinfo=UTC)
                if exp <= now:
                    continue
            sim = _cosine_similarity(q_vec, _tokenize_counts(r.content))
            score = round((sim * 0.8) + (r.relevance_score * 0.2), 4)
            if sim > 0 or not query.strip():
                scored.append((score, r))

        scored.sort(key=lambda pair: (-pair[0], pair[1].created_at))
        return [
            {
                "id": r.id,
                "layer": r.layer,
                "namespace": r.namespace,
                "content": r.content,
                "source_type": r.source_type,
                "provenance_ref": r.provenance_ref,
                "trust_level": r.trust_level,
                "sensitive_flag": r.sensitive_flag,
                "score": score,
                "expires_at": r.expires_at.isoformat() if r.expires_at else None,
                "created_at": r.created_at.isoformat(),
            }
            for score, r in scored[:limit]
        ]

    async def list_records(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        layer: str | None = None,
        limit: int = 100,
    ) -> list[MemoryRecordRow]:
        stmt = (
            select(MemoryRecordRow)
            .where(MemoryRecordRow.user_id == user_id)
            .order_by(desc(MemoryRecordRow.created_at))
            .limit(limit)
        )
        if layer:
            stmt = stmt.where(MemoryRecordRow.layer == layer)
        return list((await session.execute(stmt)).scalars().all())

    async def delete(self, session: AsyncSession, *, user_id: str, memory_id: str) -> bool:
        row = await session.get(MemoryRecordRow, memory_id)
        if row is None or row.user_id != user_id:
            return False
        await session.delete(row)
        await session.flush()
        return True
