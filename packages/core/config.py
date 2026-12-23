"""Configuration management backed by environment variables and .env files."""

from __future__ import annotations

import os
import secrets
import warnings
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_data_dir() -> str:
    return "/tmp/orchestra_data" if os.environ.get("VERCEL") else "./data"


def _default_database_url() -> str:
    if os.environ.get("VERCEL"):
        return "sqlite+aiosqlite:////tmp/orchestra_data/orchestra.db"
    return "sqlite+aiosqlite:///./data/orchestra.db"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ORCHESTRA_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Runtime
    env: str = "development"
    runtime_mode: str = "local"  # "local" | "production"
    log_level: str = "INFO"
    json_logs: bool = True

    # Security
    jwt_secret: str = Field(default="")
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    desktop_service_token: str = Field(default="")
    allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Storage & Infra
    database_url: str = Field(default_factory=_default_database_url)
    rabbitmq_url: str = ""
    redis_url: str = ""
    qdrant_mode: str = "local"
    qdrant_path: str = "./data/qdrant"
    qdrant_url: str = ""
    qdrant_api_key: str = ""

    # LLM Provider
    llm_provider: str = "none"  # openai | anthropic | gemini | ollama | none
    llm_model: str = ""
    llm_base_url: str = ""
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    gemini_api_key: str = ""

    # SMTP Email Transport
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_use_tls: bool = True

    # Desktop Automation Companion
    desktop_host: str = "127.0.0.1"
    desktop_port: int = 8006
    data_dir: str = Field(default_factory=_default_data_dir)
    artifacts_dir: str = Field(default_factory=lambda: f"{_default_data_dir()}/artifacts")
    estop_file: str = Field(default_factory=lambda: f"{_default_data_dir()}/estop.flag")

    # Observability
    otel_exporter_endpoint: str = ""
    metrics_enabled: bool = True

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.env.lower() == "production" or self.runtime_mode.lower() == "production"

    def ensure_runtime_dirs(self) -> None:
        Path(self.data_dir).mkdir(parents=True, exist_ok=True)
        Path(self.artifacts_dir).mkdir(parents=True, exist_ok=True)
        Path(self.estop_file).parent.mkdir(parents=True, exist_ok=True)

    def resolve_jwt_secret(self) -> str:
        placeholder = self.jwt_secret.startswith("CHANGE_ME")
        if self.jwt_secret and not placeholder:
            return self.jwt_secret
        if self.is_production:
            raise RuntimeError("ORCHESTRA_JWT_SECRET must be set to a strong secret in production.")
        warnings.warn(
            "ORCHESTRA_JWT_SECRET is unset; generating ephemeral local dev signing key.",
            RuntimeWarning,
            stacklevel=2,
        )
        object.__setattr__(self, "jwt_secret", secrets.token_urlsafe(48))
        return self.jwt_secret

    def resolve_desktop_token(self) -> str:
        placeholder = self.desktop_service_token.startswith("CHANGE_ME")
        if self.desktop_service_token and not placeholder:
            return self.desktop_service_token
        if self.is_production:
            raise RuntimeError("ORCHESTRA_DESKTOP_SERVICE_TOKEN must be set in production.")
        object.__setattr__(self, "desktop_service_token", secrets.token_urlsafe(32))
        return self.desktop_service_token


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_runtime_dirs()
    return settings
