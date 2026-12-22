"""Pluggable LLM layer. The rest of the code depends only on `LLMProvider`; swapping
GPT for an Ollama model (or anything else) is configuration (spec EF-54, §6.3)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.core.config import Settings, get_settings


class LLMNotConfigured(Exception):
    pass


class LLMError(Exception):
    pass


@dataclass
class LLMResult:
    data: dict[str, Any]
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None


class LLMProvider(Protocol):
    name: str

    async def complete_json(
        self, system: str, user: str, schema: dict[str, Any], schema_name: str
    ) -> LLMResult: ...


class NullProvider:
    name = "none"

    async def complete_json(self, system, user, schema, schema_name) -> LLMResult:
        raise LLMNotConfigured("No LLM provider configured")


def _openai_tuning(model: str) -> dict[str, Any]:
    """Models since GPT-5 reason before answering: they take an effort level and reject
    `temperature` with HTTP 400. The GPT-4 family is the other way round."""
    return {"temperature": 0.2} if model.startswith("gpt-4") else {"reasoning_effort": "low"}


class OpenAIProvider:
    name = "openai"

    def __init__(self, s: Settings, client: httpx.AsyncClient | None = None):
        if not s.openai_api_key:
            raise LLMNotConfigured("WP_OPENAI_API_KEY is not set")
        self._s = s
        self._client = client or httpx.AsyncClient(
            base_url=s.openai_base_url,
            timeout=s.llm_timeout_s,
            headers={"Authorization": f"Bearer {s.openai_api_key.get_secret_value()}"},
        )

    async def complete_json(self, system, user, schema, schema_name) -> LLMResult:
        body = {
            "model": self._s.openai_model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "schema": schema, "strict": True},
            },
            **_openai_tuning(self._s.openai_model),
        }
        r = await self._client.post("/chat/completions", json=body)
        if r.status_code >= 400:
            raise LLMError(f"OpenAI HTTP {r.status_code}: {r.text[:300]}")
        j = r.json()
        try:
            data = json.loads(j["choices"][0]["message"]["content"])
        except (KeyError, IndexError, json.JSONDecodeError) as e:
            raise LLMError("Malformed OpenAI response") from e
        u = j.get("usage") or {}
        return LLMResult(
            data,
            j.get("model", self._s.openai_model),
            u.get("prompt_tokens"),
            u.get("completion_tokens"),
        )


class OllamaProvider:
    name = "ollama"

    def __init__(self, s: Settings, client: httpx.AsyncClient | None = None):
        self._s = s
        self._client = client or httpx.AsyncClient(
            base_url=s.ollama_base_url, timeout=s.llm_timeout_s
        )

    async def complete_json(self, system, user, schema, schema_name) -> LLMResult:
        body = {
            "model": self._s.ollama_model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "format": schema,
            "stream": False,
            "options": {"temperature": 0.2},
        }
        r = await self._client.post("/api/chat", json=body)
        if r.status_code >= 400:
            raise LLMError(f"Ollama HTTP {r.status_code}: {r.text[:300]}")
        j = r.json()
        try:
            data = json.loads(j["message"]["content"])
        except (KeyError, json.JSONDecodeError) as e:
            raise LLMError("Malformed Ollama response") from e
        return LLMResult(
            data, self._s.ollama_model, j.get("prompt_eval_count"), j.get("eval_count")
        )


def get_provider(s: Settings | None = None) -> LLMProvider:
    s = s or get_settings()
    try:
        if s.llm_provider == "openai":
            return OpenAIProvider(s)
        if s.llm_provider == "ollama":
            return OllamaProvider(s)
    except LLMNotConfigured:
        pass
    return NullProvider()
