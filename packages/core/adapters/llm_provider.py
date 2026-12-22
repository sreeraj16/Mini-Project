"""Pluggable LLM provider adapter supporting OpenAI, Anthropic, Gemini, and Ollama.

Never fabricates responses when credentials are missing — raises CredentialsRequiredError.
"""

from __future__ import annotations

from typing import Any

import httpx

from packages.contracts.errors import CredentialsRequiredError
from packages.core.config import Settings
from packages.core.ports import LLMProviderPort


class ConfigurableLLMProvider(LLMProviderPort):
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._provider = (settings.llm_provider or "none").lower().strip()

    @property
    def provider_name(self) -> str:
        return self._provider

    @property
    def is_configured(self) -> bool:
        if self._provider == "openai":
            return bool(self._settings.openai_api_key)
        if self._provider == "anthropic":
            return bool(self._settings.anthropic_api_key)
        if self._provider == "gemini":
            return bool(self._settings.gemini_api_key)
        if self._provider == "ollama":
            return bool(self._settings.llm_base_url or "http://127.0.0.1:11434")
        return False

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

        if self._provider == "openai":
            model = self._settings.llm_model or "gpt-4o-mini"
            url = (self._settings.llm_base_url or "https://api.openai.com/v1").rstrip("/") + "/chat/completions"
            headers = {"Authorization": f"Bearer {self._settings.openai_api_key}"}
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
                "provider": "openai",
                "model": model,
                "content": data["choices"][0]["message"]["content"],
                "prompt_tokens": usage.get("prompt_tokens", 0),
                "completion_tokens": usage.get("completion_tokens", 0),
            }

        if self._provider == "anthropic":
            model = self._settings.llm_model or "claude-3-5-sonnet-20241022"
            url = (self._settings.llm_base_url or "https://api.anthropic.com").rstrip("/") + "/v1/messages"
            headers = {
                "x-api-key": self._settings.anthropic_api_key,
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
            model = self._settings.llm_model or "gemini-3.5-flash-lite"
            base = (self._settings.llm_base_url or "https://generativelanguage.googleapis.com").rstrip("/")
            url = f"{base}/v1beta/models/{model}:generateContent"
            params = {"key": self._settings.gemini_api_key}
            body = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"parts": [{"text": user_prompt}]}],
                "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
            }
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(url, params=params, json=body)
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
            model = self._settings.llm_model or "llama3.1"
            base = (self._settings.llm_base_url or "http://127.0.0.1:11434").rstrip("/")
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
