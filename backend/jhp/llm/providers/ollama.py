"""Ollama adapter (local model, TRIAGE tier only): /api/chat with a JSON-schema `format`, no tools.

The base URL comes from JHP_OLLAMA_URL (operator environment), never from user-editable settings or the UI.
"""
from __future__ import annotations

import os
from typing import Any
from urllib.parse import urlsplit

import httpx
from contracts.env import ENV_VARS
from contracts.models import Tier
from contracts.ports import LLMRequest

from jhp.llm.catalog import Usage
from jhp.llm.errors import ProviderError
from jhp.llm.providers.base import REPAIR_PROMPT, BaseProvider, Prepared, Reply, Repair
from jhp.llm.redact import redact

URL_ENV = "JHP_OLLAMA_URL"
PROBE_TOKENS = 16
PROBE_PROMPT = "Reply with the single word OK."


def ollama_url_from_env(environ: dict[str, str] | None = None) -> str:
    """Validated base URL (http/https, a host, no credentials, no path or query)."""
    env = os.environ if environ is None else environ
    raw = (env.get(URL_ENV) or ENV_VARS[URL_ENV].default).strip()
    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise ValueError(f"{URL_ENV} must be an http(s) URL without credentials")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ValueError(f"{URL_ENV} must not contain a path, query or fragment")
    return f"{parts.scheme}://{parts.netloc}"


def classify(exc: Exception) -> ProviderError:
    if isinstance(exc, httpx.TimeoutException):
        return ProviderError("timeout")
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if status == 404:
            return ProviderError("bad_output", "the model is not available on the local Ollama server")
        if status >= 500 or status == 429:
            return ProviderError("overloaded")
        return ProviderError("bad_output", "the local Ollama server rejected the request")
    return ProviderError("network")


class OllamaProvider(BaseProvider):
    id = "ollama"
    secret_name = None
    allowed_tiers = frozenset({Tier.TRIAGE})

    def __init__(self, *, base_url: str | None = None, transport: httpx.AsyncBaseTransport | None = None,
                 **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._base_url = base_url or ollama_url_from_env()
        self.host = urlsplit(self._base_url).hostname or ""
        self._transport = transport

    def build_request(self, model: str, req: LLMRequest, prepared: Prepared, schema: dict[str, Any],
                      repair: Repair | None, max_tokens: int | None = None) -> dict[str, Any]:
        system = "\n\n".join([prepared.system, *prepared.prefix_blocks])
        messages: list[dict[str, str]] = [{"role": "system", "content": system},
                                          {"role": "user", "content": prepared.user_text}]
        if repair is not None:
            messages += [{"role": "assistant", "content": repair.bad_text or "(empty reply)"},
                         {"role": "user", "content": REPAIR_PROMPT.format(issues=redact(repair.issues))}]
        return {"model": model, "stream": False, "format": schema, "messages": messages,
                "options": {"num_predict": max_tokens or req.max_output_tokens, "temperature": 0}}

    def _client(self, timeout_s: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self._base_url, transport=self._transport, timeout=timeout_s,
                                 follow_redirects=False)

    async def _chat(self, payload: dict[str, Any], timeout_s: float) -> Reply:
        try:
            async with self._client(timeout_s) as client:
                response = await client.post("/api/chat", json=payload)
                response.raise_for_status()
                data = response.json()
            message = data.get("message") or {}
            usage = Usage(input_tokens=int(data.get("prompt_eval_count") or 0), output_tokens=int(data.get("eval_count") or 0))
            return Reply(text=str(message.get("content") or ""), usage=usage, truncated=data.get("done_reason") == "length")
        except ProviderError:
            raise
        except Exception as exc:
            raise classify(exc) from None

    async def _send(self, secret: str | None, model: str, req: LLMRequest, prepared: Prepared,
                    schema: dict[str, Any], repair: Repair | None) -> Reply:
        return await self._chat(self.build_request(model, req, prepared, schema, repair), req.timeout_s)

    async def _probe(self, secret: str | None, model: str) -> list[str]:
        payload = {"model": model, "stream": False, "messages": [{"role": "user", "content": PROBE_PROMPT}],
                   "options": {"num_predict": PROBE_TOKENS}}
        await self._chat(payload, 60)
        try:
            async with self._client(30) as client:
                response = await client.get("/api/tags")
                response.raise_for_status()
                return sorted(str(m["name"]) for m in response.json().get("models", []))
        except Exception as exc:
            raise classify(exc) from None
