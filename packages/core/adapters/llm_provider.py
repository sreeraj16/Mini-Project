"""Pluggable LLM provider adapter supporting OpenAI, Anthropic, Gemini, OpenRouter, Ollama, and Custom OpenAI-compatible servers.

Never fabricates responses when credentials are missing — raises CredentialsRequiredError.
"""

from __future__ import annotations

import base64
import time
from typing import Any

import httpx

from packages.contracts.errors import CredentialsRequiredError
from packages.core.config import Settings
from packages.core.ports import LLMProviderPort

# 1x1 transparent PNG for testing OpenAI-compatible vision endpoints safely
_TEST_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)

_PRESET_MODELS: dict[str, list[str]] = {
    "none": ["local-commands"],
    "openai": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1"],
    "gemini": ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash", "gemini-1.5-flash"],
    "openrouter": ["google/gemini-2.5-flash", "openai/gpt-4o-mini", "anthropic/claude-3.5-sonnet", "meta-llama/llama-3.3-70b-instruct"],
    "groq": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant", "mixtral-8x7b-32768"],
    "anthropic": ["claude-3-5-sonnet-20241022", "claude-3-5-haiku-20241022", "claude-3-7-sonnet-20250219"],
    "ollama": ["llama3.1", "llama3.2-vision", "qwen2.5vl", "llava"],
    "custom": [],
}

_PREFERRED_MODELS: dict[str, list[str]] = {
    "gemini": ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash", "gemini-2.5-pro", "gemini-1.5-pro"],
    "openai": ["gpt-4o-mini", "gpt-4.1-mini", "gpt-4o", "gpt-4.1"],
    "openrouter": ["google/gemini-2.5-flash", "openai/gpt-4o-mini", "anthropic/claude-3.5-sonnet"],
    "groq": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant", "gemma2-9b-it"],
    "anthropic": ["claude-3-5-sonnet-20241022", "claude-3-5-haiku-20241022", "claude-3-7-sonnet-20250219"],
    "ollama": ["llama3.2-vision", "llama3.1", "qwen2.5vl", "llava"],
}


def _clean_api_key(raw: str) -> str:
    s = (raw or "").strip().strip('"').strip("'").strip()
    if s.lower().startswith("bearer "):
        s = s[7:].strip()
    return s


def detect_provider_from_key(raw: str) -> str:
    """Detect AI provider directly from an API key prefix or local/custom URL."""
    s = _clean_api_key(raw)
    if not s:
        return "none"
    if s.startswith("http://") or s.startswith("https://"):
        return "ollama" if "11434" in s else "custom"
    if s.startswith("AIza") or s.startswith("AQ."):
        return "gemini"
    if s.startswith("sk-or-"):
        return "openrouter"
    if s.startswith("sk-ant-"):
        return "anthropic"
    if s.startswith("gsk_"):
        return "groq"
    if s.startswith("sk-"):
        return "openai"
    return "unknown"


def _pick_best_model(provider: str, models: list[str]) -> str:
    if not models:
        return (_PRESET_MODELS.get(provider) or [""])[0]
    prefs = _PREFERRED_MODELS.get(provider, [])
    for pref in prefs:
        if pref in models:
            return pref
    for pref in prefs:
        hit = next((m for m in models if pref in m and "embed" not in m.lower() and "tts" not in m.lower() and "image" not in m.lower()), None)
        if hit:
            return hit
    return next((m for m in models if not any(x in m.lower() for x in ("embed", "whisper", "tts", "dall-e", "imagen", "moderation"))), models[0])


def _mask_key(key: str) -> str:
    k = (key or "").strip()
    if not k:
        return ""
    if len(k) <= 8:
        return "*" * len(k)
    return f"{k[:4]}...{k[-4:]}"


class ConfigurableLLMProvider(LLMProviderPort):
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._provider = (settings.llm_provider or "none").lower().strip()
        self._model = (settings.llm_model or "").strip()
        self._base_url = (settings.llm_base_url or "").strip()
        self._api_keys: dict[str, str] = {
            "openai": settings.openai_api_key or "",
            "anthropic": settings.anthropic_api_key or "",
            "gemini": settings.gemini_api_key or "",
            "openrouter": "",
            "groq": "",
            "custom": "",
        }
        self._approval_mode: str = "hands-free"

    @property
    def provider_name(self) -> str:
        return self._provider

    @property
    def active_model(self) -> str:
        if self._model:
            return self._model
        defaults = {
            "openai": "gpt-4o-mini",
            "anthropic": "claude-3-5-sonnet-20241022",
            "gemini": "gemini-2.5-flash",
            "openrouter": "google/gemini-2.5-flash",
            "groq": "llama-3.3-70b-versatile",
            "ollama": "llama3.1",
            "custom": "",
            "none": "local-commands",
        }
        return defaults.get(self._provider, "")

    @property
    def active_base_url(self) -> str:
        if self._base_url:
            return self._base_url
        defaults = {
            "openai": "https://api.openai.com/v1",
            "anthropic": "https://api.anthropic.com",
            "gemini": "https://generativelanguage.googleapis.com",
            "openrouter": "https://openrouter.ai/api/v1",
            "groq": "https://api.groq.com/openai/v1",
            "ollama": "http://127.0.0.1:11434",
        }
        return defaults.get(self._provider, "")

    @property
    def approval_mode(self) -> str:
        return self._approval_mode

    def _current_key(self, provider: str | None = None) -> str:
        p = (provider or self._provider).lower().strip()
        return self._api_keys.get(p, "")

    def configure(
        self,
        *,
        provider: str,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        approval_mode: str | None = None,
    ) -> dict[str, Any]:
        p = (provider or "none").lower().strip()
        if p == "auto":
            p = detect_provider_from_key(api_key or base_url or "")
        if p == "local":
            p = "none"
        if p not in ("none", "openai", "anthropic", "gemini", "openrouter", "groq", "ollama", "custom"):
            raise ValueError(f"Unsupported provider '{provider}'.")
        self._provider = p
        if api_key is not None and api_key.strip():
            self._api_keys[p] = api_key.strip()
        if model is not None:
            self._model = model.strip()
        if base_url is not None:
            self._base_url = base_url.strip()
        if approval_mode in ("hands-free", "sensitive", "always"):
            self._approval_mode = approval_mode
        return self.status_summary()

    def status_summary(self) -> dict[str, Any]:
        p = self._provider
        key = self._current_key(p)
        display_names = {
            "none": "Local commands",
            "openai": "OpenAI",
            "gemini": "Google Gemini",
            "openrouter": "OpenRouter",
            "groq": "Groq",
            "anthropic": "Anthropic",
            "ollama": "Ollama (Local)",
            "custom": "Custom API",
        }
        label = display_names.get(p, p.title())
        mdl = self.active_model
        return {
            "provider": p,
            "display_name": label,
            "model": mdl,
            "label_with_model": label if p == "none" else (f"{label} · {mdl}" if mdl else label),
            "base_url": self.active_base_url,
            "configured": self.is_configured,
            "key_hint": _mask_key(key),
            "approval_mode": self._approval_mode,
            "providers": [
                {
                    "id": pid,
                    "name": display_names[pid],
                    "configured": bool(self._api_keys.get(pid)) if pid not in ("none", "ollama", "custom") else (True if pid == "none" else bool(pid == p and self._base_url)),
                    "key_hint": _mask_key(self._api_keys.get(pid, "")),
                    "preset_models": _PRESET_MODELS.get(pid, []),
                    "requires_key": pid in ("openai", "gemini", "openrouter", "groq", "anthropic"),
                }
                for pid in ("none", "openai", "gemini", "openrouter", "groq", "anthropic", "ollama", "custom")
            ],
        }

    def export_persistent_config(self) -> dict[str, Any]:
        """Serialize runtime connection config for local DB persistence."""
        return {
            "provider": self._provider,
            "model": self._model,
            "base_url": self._base_url,
            "api_keys": {k: v for k, v in self._api_keys.items() if v},
            "approval_mode": self._approval_mode,
        }

    def restore_persistent_config(self, cfg: dict[str, Any]) -> None:
        if not isinstance(cfg, dict):
            return
        keys = cfg.get("api_keys")
        if isinstance(keys, dict):
            for k, v in keys.items():
                if isinstance(v, str) and v.strip():
                    self._api_keys[k] = v.strip()
        if cfg.get("provider"):
            self._provider = str(cfg["provider"]).lower().strip()
        if cfg.get("model") is not None:
            self._model = str(cfg.get("model") or "").strip()
        if cfg.get("base_url") is not None:
            self._base_url = str(cfg.get("base_url") or "").strip()
        if cfg.get("approval_mode") in ("hands-free", "sensitive", "always"):
            self._approval_mode = str(cfg["approval_mode"])

    @property
    def is_configured(self) -> bool:
        if self._provider == "openai":
            return bool(self._api_keys.get("openai"))
        if self._provider == "anthropic":
            return bool(self._api_keys.get("anthropic"))
        if self._provider == "gemini":
            return bool(self._api_keys.get("gemini"))
        if self._provider == "openrouter":
            return bool(self._api_keys.get("openrouter"))
        if self._provider == "groq":
            return bool(self._api_keys.get("groq"))
        if self._provider == "ollama":
            return bool(self._base_url or "http://127.0.0.1:11434")
        if self._provider == "custom":
            return bool(self._base_url)
        return False

    async def detect_key_and_model(
        self,
        *,
        api_key: str = "",
        base_url: str = "",
        preferred_provider: str | None = None,
    ) -> dict[str, Any]:
        """Auto-detect provider from key prefix/URL (or live probe), query /models, and pick the best model."""
        raw_key = _clean_api_key(api_key)
        raw_url = (base_url or "").strip()
        p = (preferred_provider or "").lower().strip()
        if not p or p == "auto":
            p = detect_provider_from_key(raw_key or raw_url)
        display_names = {
            "none": "Local commands",
            "openai": "OpenAI",
            "gemini": "Google Gemini",
            "openrouter": "OpenRouter",
            "groq": "Groq",
            "anthropic": "Anthropic",
            "ollama": "Ollama (Local)",
            "custom": "Custom API",
            "unknown": "Unknown provider",
        }
        default_urls = {
            "openai": "https://api.openai.com/v1",
            "gemini": "https://generativelanguage.googleapis.com",
            "openrouter": "https://openrouter.ai/api/v1",
            "groq": "https://api.groq.com/openai/v1",
            "anthropic": "https://api.anthropic.com",
            "ollama": "http://127.0.0.1:11434/v1",
        }

        # If key prefix isn't recognized and no custom URL was given, probe major providers safely
        if p == "unknown" and raw_key and not raw_url:
            for candidate in ("gemini", "openai", "groq", "openrouter"):
                probe = await self.list_models(
                    provider=candidate,
                    base_url=default_urls[candidate],
                    api_key=raw_key,
                )
                if probe.get("source") == "live":
                    models = probe.get("models") or _PRESET_MODELS.get(candidate, [])
                    recommended = _pick_best_model(candidate, models)
                    return {
                        "ok": True,
                        "provider": candidate,
                        "display_name": display_names[candidate],
                        "base_url": default_urls[candidate],
                        "model": recommended,
                        "models": models,
                        "source": "live",
                        "warning": None,
                        "message": f"Detected {display_names[candidate]} · using {recommended} ({len(models)} model(s) available)",
                    }
            return {
                "ok": False,
                "provider": "unknown",
                "display_name": "Unknown provider",
                "base_url": "",
                "model": "",
                "models": [],
                "source": "error",
                "warning": "unrecognized_key",
                "message": "Could not auto-detect this key. Please select the provider tab above (Google Gemini, OpenAI, OpenRouter, Groq, Anthropic) or use Connect server for a custom URL.",
            }

        if p == "custom" and not raw_url:
            return {
                "ok": False,
                "provider": "custom",
                "display_name": "Custom API",
                "base_url": "",
                "model": "",
                "models": [],
                "source": "error",
                "warning": "missing_base_url",
                "message": "Custom API requires a server Base URL (starting with http:// or https://). Use Connect server or pick a provider tab.",
            }

        eff_url = raw_url or default_urls.get(p, "")
        listing = await self.list_models(provider=p, base_url=eff_url, api_key=raw_key or self._current_key(p))
        models = listing.get("models") or _PRESET_MODELS.get(p, [])
        recommended = _pick_best_model(p, models)
        source = listing.get("source", "preset")
        warning = listing.get("warning")
        return {
            "ok": source in ("live", "builtin") or (p == "anthropic" and bool(raw_key)),
            "provider": p,
            "display_name": display_names.get(p, p.title()),
            "base_url": eff_url,
            "model": recommended,
            "models": models,
            "source": source,
            "warning": warning,
            "message": (
                f"Detected {display_names.get(p, p)} · using {recommended} ({len(models)} model(s) available)"
                if source == "live"
                else f"Detected {display_names.get(p, p)} · recommended {recommended}"
                + (f" ({warning})" if warning else "")
            ),
        }

    async def list_models(
        self,
        *,
        provider: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
    ) -> dict[str, Any]:
        p = (provider or self._provider).lower().strip()
        if p in ("none", "local"):
            return {"provider": "none", "models": ["local-commands"], "source": "builtin"}
        key = _clean_api_key(api_key if api_key is not None else self._current_key(p))
        url_base = (base_url if base_url is not None else self.active_base_url).rstrip("/")
        if p in ("openai", "openrouter", "groq", "custom"):
            default_b = {
                "openrouter": "https://openrouter.ai/api/v1",
                "groq": "https://api.groq.com/openai/v1",
                "openai": "https://api.openai.com/v1",
            }.get(p, "")
            effective_base = (url_base or default_b).rstrip("/")
            if not effective_base.startswith(("http://", "https://")):
                return {
                    "provider": p,
                    "models": _PRESET_MODELS.get(p, []),
                    "source": "error",
                    "warning": "Please enter a full Base URL starting with http:// or https://.",
                }
            target = effective_base + "/models"
            headers = {"Authorization": f"Bearer {key}"} if key else {}
            try:
                async with httpx.AsyncClient(timeout=8.0) as client:
                    resp = await client.get(target, headers=headers)
                    resp.raise_for_status()
                    data = resp.json()
                raw_items = data.get("data", []) if isinstance(data, dict) else []
                models = [str(m.get("id")) for m in raw_items if isinstance(m, dict) and m.get("id")][:80]
                return {"provider": p, "models": models or _PRESET_MODELS.get(p, []), "source": "live"}
            except Exception as exc:
                return {"provider": p, "models": _PRESET_MODELS.get(p, []), "source": "preset", "warning": str(exc)}
        if p == "ollama":
            target = (url_base or "http://127.0.0.1:11434").removesuffix("/v1") + "/api/tags"
            try:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.get(target)
                    resp.raise_for_status()
                    data = resp.json()
                models = [str(m.get("name")) for m in data.get("models", []) if m.get("name")]
                return {"provider": p, "models": models or _PRESET_MODELS["ollama"], "source": "live"}
            except Exception as exc:
                return {"provider": p, "models": _PRESET_MODELS["ollama"], "source": "preset", "warning": str(exc)}
        if p == "gemini" and key:
            target = f"{url_base or 'https://generativelanguage.googleapis.com'}/v1beta/models"
            try:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    resp = await client.get(target, params={"key": key})
                    resp.raise_for_status()
                    data = resp.json()
                models = [
                    str(m.get("name", "")).removeprefix("models/")
                    for m in data.get("models", [])
                    if "generateContent" in (m.get("supportedGenerationMethods") or [])
                ][:60]
                return {"provider": p, "models": models or _PRESET_MODELS["gemini"], "source": "live"}
            except Exception as exc:
                return {"provider": p, "models": _PRESET_MODELS["gemini"], "source": "preset", "warning": str(exc)}
        return {"provider": p, "models": _PRESET_MODELS.get(p, []), "source": "preset"}

    async def test_connection(
        self,
        *,
        provider: str,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        test_vision: bool = False,
    ) -> dict[str, Any]:
        p = (provider or "none").lower().strip()
        if p in ("none", "local"):
            return {"ok": True, "provider": "none", "latency_ms": 1, "message": "Local built-in commands ready."}
        t0 = time.monotonic()
        key = (api_key if api_key is not None else self._current_key(p)).strip()
        url_base = (base_url if base_url is not None else self.active_base_url).rstrip("/")
        mdl = (model or self.active_model or "").strip()

        if p in ("custom", "openrouter", "openai", "groq", "ollama"):
            effective_base = url_base
            if not effective_base:
                effective_base = {
                    "openai": "https://api.openai.com/v1",
                    "openrouter": "https://openrouter.ai/api/v1",
                    "groq": "https://api.groq.com/openai/v1",
                    "ollama": "http://127.0.0.1:11434/v1",
                }.get(p, "")
            if not effective_base:
                return {"ok": False, "provider": p, "latency_ms": 0, "message": "Server base URL is required."}
            if p == "ollama" and not effective_base.endswith("/v1"):
                effective_base = effective_base + "/v1"
            headers = {"Authorization": f"Bearer {key}"} if key else {}
            try:
                async with httpx.AsyncClient(timeout=20.0) as client:
                    m_resp = await client.get(f"{effective_base}/models", headers=headers)
                    m_resp.raise_for_status()
                    m_data = m_resp.json()
                    found = [str(m.get("id")) for m in (m_data.get("data") or []) if m.get("id")]
                    chosen = mdl or (found[0] if found else "")
                    vision_ok = None
                    if test_vision and chosen:
                        content: list[dict[str, Any]] = [
                            {"type": "text", "text": "Reply with OK."},
                            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{_TEST_PNG_B64}"}},
                        ]
                        c_resp = await client.post(
                            f"{effective_base}/chat/completions",
                            headers=headers,
                            json={"model": chosen, "max_tokens": 10, "messages": [{"role": "user", "content": content}]},
                        )
                        vision_ok = c_resp.status_code < 400
                        if not vision_ok:
                            return {
                                "ok": False,
                                "provider": p,
                                "latency_ms": int((time.monotonic() - t0) * 1000),
                                "models": found[:30],
                                "vision_ok": False,
                                "message": f"/models succeeded ({len(found)} models), but sample image check returned HTTP {c_resp.status_code}.",
                            }
                return {
                    "ok": True,
                    "provider": p,
                    "model": chosen,
                    "models": found[:30],
                    "vision_ok": vision_ok,
                    "latency_ms": int((time.monotonic() - t0) * 1000),
                    "message": f"Connected to {effective_base} ({len(found)} model(s) found).",
                }
            except Exception as exc:
                return {"ok": False, "provider": p, "latency_ms": int((time.monotonic() - t0) * 1000), "message": str(exc)}

        if p == "gemini":
            if not key:
                return {"ok": False, "provider": p, "latency_ms": 0, "message": "Gemini API key is required."}
            try:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    resp = await client.get(f"{url_base or 'https://generativelanguage.googleapis.com'}/v1beta/models", params={"key": key})
                    resp.raise_for_status()
                return {"ok": True, "provider": p, "latency_ms": int((time.monotonic() - t0) * 1000), "message": "Google Gemini API key verified."}
            except Exception as exc:
                return {"ok": False, "provider": p, "latency_ms": int((time.monotonic() - t0) * 1000), "message": str(exc)}

        if p == "anthropic":
            if not key:
                return {"ok": False, "provider": p, "latency_ms": 0, "message": "Anthropic API key is required."}
            return {"ok": True, "provider": p, "latency_ms": int((time.monotonic() - t0) * 1000), "message": "Anthropic key saved (will verify on first request)."}

        return {"ok": False, "provider": p, "latency_ms": 0, "message": f"Unsupported provider '{p}'."}

    async def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.2,
        max_tokens: int = 2048,
    ) -> dict[str, Any]:
        if not self.is_configured:
            raise CredentialsRequiredError(
                provider=self._provider,
                message=(
                    f"LLM provider '{self._provider}' is not configured with credentials. "
                    "Set ORCHESTRA_LLM_PROVIDER and the matching API key (or Ollama base URL) in .env."
                ),
            )

        if self._provider in ("openai", "openrouter", "groq", "custom"):
            key = self._current_key(self._provider)
            default_base = {
                "openrouter": "https://openrouter.ai/api/v1",
                "groq": "https://api.groq.com/openai/v1",
            }.get(self._provider, "https://api.openai.com/v1")
            base = (self._base_url or default_base).rstrip("/")
            model = self.active_model or ("llama-3.3-70b-versatile" if self._provider == "groq" else "gpt-4o-mini")
            url = base + "/chat/completions"
            headers = {"Authorization": f"Bearer {key}"} if key else {}
            body = {
                "model": model,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(url, headers=headers, json=body)
                resp.raise_for_status()
                data = resp.json()
            usage = data.get("usage", {})
            return {
                "provider": self._provider,
                "model": model,
                "content": data["choices"][0]["message"]["content"],
                "prompt_tokens": usage.get("prompt_tokens", 0),
                "completion_tokens": usage.get("completion_tokens", 0),
            }

        if self._provider == "anthropic":
            model = self.active_model or "claude-3-5-sonnet-20241022"
            url = (self._base_url or "https://api.anthropic.com").rstrip("/") + "/v1/messages"
            headers = {
                "x-api-key": self._current_key("anthropic"),
                "anthropic-version": "2023-06-01",
            }
            body = {
                "model": model,
                "max_tokens": max_tokens,
                "temperature": temperature,
                "system": system_prompt,
                "messages": [{"role": "user", "content": user_prompt}],
            }
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(url, headers=headers, json=body)
                resp.raise_for_status()
                data = resp.json()
            usage = data.get("usage", {})
            return {
                "provider": "anthropic",
                "model": model,
                "content": data["content"][0]["text"],
                "prompt_tokens": usage.get("input_tokens", 0),
                "completion_tokens": usage.get("output_tokens", 0),
            }

        if self._provider == "gemini":
            model = self.active_model or "gemini-2.5-flash"
            base = (self._base_url or "https://generativelanguage.googleapis.com").rstrip("/")
            params = {"key": self._current_key("gemini")}
            body = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"parts": [{"text": user_prompt}]}],
                "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
            }
            async with httpx.AsyncClient(timeout=60.0) as client:
                url = f"{base}/v1beta/models/{model}:generateContent"
                resp = await client.post(url, params=params, json=body)
                if resp.status_code == 404:
                    # Auto-discover a live working Gemini model if configured name was deprecated
                    live = await self.list_models(provider="gemini", base_url=base, api_key=params["key"])
                    fallback = _pick_best_model("gemini", [m for m in live.get("models", []) if m != model])
                    if fallback and fallback != model:
                        model = fallback
                        self._model = fallback
                        resp = await client.post(f"{base}/v1beta/models/{model}:generateContent", params=params, json=body)
                resp.raise_for_status()
                data = resp.json()
            usage = data.get("usageMetadata", {})
            return {
                "provider": "gemini",
                "model": model,
                "content": data["candidates"][0]["content"]["parts"][0]["text"],
                "prompt_tokens": usage.get("promptTokenCount", 0),
                "completion_tokens": usage.get("candidatesTokenCount", 0),
            }

        if self._provider == "ollama":
            model = self.active_model or "llama3.1"
            base = (self._base_url or "http://127.0.0.1:11434").rstrip("/").removesuffix("/v1")
            url = f"{base}/api/chat"
            body = {
                "model": model,
                "stream": False,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "options": {"temperature": temperature, "num_predict": max_tokens},
            }
            async with httpx.AsyncClient(timeout=120.0) as client:
                resp = await client.post(url, json=body)
                resp.raise_for_status()
                data = resp.json()
            return {
                "provider": "ollama",
                "model": model,
                "content": data["message"]["content"],
                "prompt_tokens": data.get("prompt_eval_count", 0),
                "completion_tokens": data.get("eval_count", 0),
            }

        raise CredentialsRequiredError(
            provider=self._provider,
            message=f"Unsupported LLM provider '{self._provider}'.",
        )
