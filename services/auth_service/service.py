"""C. Auth & Authorization Service — registration, login, JWT rotation, RBAC."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.enums import AuditOutcome, UserRole
from packages.contracts.errors import ErrorCode, OrchestraError, PermissionDeniedError
from packages.contracts.models import TokenPair
from packages.core.config import Settings
from packages.core.db_models import SessionRow, UserRow
from packages.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    sha256_text,
    verify_password,
)
from services.observability_service.service import AuditService


class AuthService:
    def __init__(self, settings: Settings, audit_service: AuditService) -> None:
        self._settings = settings
        self._audit = audit_service

    async def register_user(
        self,
        session: AsyncSession,
        *,
        email: str,
        display_name: str,
        password: str,
        role: UserRole = UserRole.OPERATOR,
    ) -> UserRow:
        normalized_email = email.strip().lower()
        existing = (
            await session.execute(select(UserRow).where(UserRow.email == normalized_email))
        ).scalar_one_or_none()
        if existing is not None:
            raise OrchestraError(
                ErrorCode.CONFLICT,
                f"Account with email '{normalized_email}' already exists.",
                status_code=409,
            )
        if len(password) < 8:
            raise OrchestraError(
                ErrorCode.VALIDATION_ERROR,
                "Password must be at least 8 characters long.",
                status_code=422,
            )
        user = UserRow(
            email=normalized_email,
            display_name=display_name.strip(),
            password_hash=hash_password(password),
            role=role.value,
            is_active=True,
        )
        session.add(user)
        await session.flush()
        await self._audit.record(
            session,
            event_type="auth.user_registered",
            actor_type="user",
            actor_id=user.id,
            user_id=user.id,
            resource_type="user",
            resource_id=user.id,
            action="register",
            details={"email": normalized_email, "role": role.value},
        )
        return user

    async def authenticate(
        self,
        session: AsyncSession,
        *,
        email: str,
        password: str,
        client_info: str = "",
    ) -> tuple[UserRow, TokenPair]:
        normalized_email = email.strip().lower()
        user = (
            await session.execute(select(UserRow).where(UserRow.email == normalized_email))
        ).scalar_one_or_none()
        if user is None or not user.is_active or not verify_password(password, user.password_hash):
            await self._audit.record(
                session,
                event_type="auth.login_failed",
                actor_type="user",
                actor_id=normalized_email,
                resource_type="session",
                resource_id="none",
                action="login",
                outcome=AuditOutcome.DENIED,
                details={"email": normalized_email},
            )
            raise PermissionDeniedError("Invalid email or password.", code=ErrorCode.UNAUTHORIZED)

        secret = self._settings.resolve_jwt_secret()
        access_token = create_access_token(
            user.id,
            user.role,
            secret,
            algorithm=self._settings.jwt_algorithm,
            expires_minutes=self._settings.access_token_expire_minutes,
            extra_claims={"email": user.email},
        )
        refresh_token, expires_at = create_refresh_token(
            user.id,
            secret,
            algorithm=self._settings.jwt_algorithm,
            expires_days=self._settings.refresh_token_expire_days,
        )
        session.add(
            SessionRow(
                user_id=user.id,
                refresh_token_hash=sha256_text(refresh_token),
                expires_at=expires_at,
                client_info=client_info[:255] if client_info else None,
            )
        )
        await session.flush()
        await self._audit.record(
            session,
            event_type="auth.login_succeeded",
            actor_type="user",
            actor_id=user.id,
            user_id=user.id,
            resource_type="session",
            resource_id=user.id,
            action="login",
            details={"client_info": client_info},
        )
        return user, TokenPair(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_in_seconds=self._settings.access_token_expire_minutes * 60,
        )

    async def refresh(self, session: AsyncSession, refresh_token: str) -> TokenPair:
        secret = self._settings.resolve_jwt_secret()
        try:
            payload = decode_token(
                refresh_token,
                secret,
                algorithm=self._settings.jwt_algorithm,
                expected_type="refresh",
            )
        except Exception as exc:
            raise PermissionDeniedError("Invalid or expired refresh token.", code=ErrorCode.UNAUTHORIZED) from exc

        token_hash = sha256_text(refresh_token)
        sess = (
            await session.execute(select(SessionRow).where(SessionRow.refresh_token_hash == token_hash))
        ).scalar_one_or_none()
        now = datetime.now(UTC)
        if sess is None or sess.revoked_at is not None:
            raise PermissionDeniedError("Refresh session is revoked or missing.", code=ErrorCode.UNAUTHORIZED)
        sess_exp = sess.expires_at if sess.expires_at.tzinfo else sess.expires_at.replace(tzinfo=UTC)
        if sess_exp <= now:
            raise PermissionDeniedError("Refresh session has expired.", code=ErrorCode.UNAUTHORIZED)

        user = (
            await session.execute(select(UserRow).where(UserRow.id == payload["sub"]))
        ).scalar_one_or_none()
        if user is None or not user.is_active:
            raise PermissionDeniedError("User account is inactive.", code=ErrorCode.UNAUTHORIZED)

        # Rotate refresh token
        sess.revoked_at = now
        new_access = create_access_token(
            user.id,
            user.role,
            secret,
            algorithm=self._settings.jwt_algorithm,
            expires_minutes=self._settings.access_token_expire_minutes,
            extra_claims={"email": user.email},
        )
        new_refresh, new_exp = create_refresh_token(
            user.id,
            secret,
            algorithm=self._settings.jwt_algorithm,
            expires_days=self._settings.refresh_token_expire_days,
        )
        session.add(
            SessionRow(
                user_id=user.id,
                refresh_token_hash=sha256_text(new_refresh),
                expires_at=new_exp,
                client_info=sess.client_info,
            )
        )
        await session.flush()
        return TokenPair(
            access_token=new_access,
            refresh_token=new_refresh,
            expires_in_seconds=self._settings.access_token_expire_minutes * 60,
        )

    async def revoke_refresh_token(self, session: AsyncSession, refresh_token: str) -> None:
        token_hash = sha256_text(refresh_token)
        sess = (
            await session.execute(select(SessionRow).where(SessionRow.refresh_token_hash == token_hash))
        ).scalar_one_or_none()
        if sess is not None and sess.revoked_at is None:
            sess.revoked_at = datetime.now(UTC)
            await session.flush()

    async def get_user_from_access_token(self, session: AsyncSession, token: str) -> UserRow:
        secret = self._settings.resolve_jwt_secret()
        try:
            payload = decode_token(
                token,
                secret,
                algorithm=self._settings.jwt_algorithm,
                expected_type="access",
            )
        except Exception as exc:
            raise PermissionDeniedError("Invalid or expired access token.", code=ErrorCode.UNAUTHORIZED) from exc
        user = (
            await session.execute(select(UserRow).where(UserRow.id == payload["sub"]))
        ).scalar_one_or_none()
        if user is None or not user.is_active:
            raise PermissionDeniedError("User account is inactive or missing.", code=ErrorCode.UNAUTHORIZED)
        return user
