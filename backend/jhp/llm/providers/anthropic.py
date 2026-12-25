"""Anthropic adapter: Messages API, structured outputs via output_config.format, tool-less, prompt caching.

Verified against the official Claude API docs (2026-12): no `tools`, no `tool_choice` (forced tool use
400s on Sonnet 5.5 and Opus 5.5), no `thinking` parameter (it cannot be disabled on those models; depth
is controlled with output_config.effort), refusals arrive as stop_reason "refusal".
"""
from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import anthropic
import httpx2
from anthropic import transform_schema
from contracts.models import SecretName
from contracts.ports import LLMRequest

from jhp.llm.catalog import Usage, load_catalog
from jhp.llm.errors import ProviderError, connection_failure
from jhp.llm.providers.base import BaseProvider, KeyHolder, Prepared, Reply, Repair, repair_text

HOST = "api.anthropic.com"
BASE_URL = f"https://{HOST}"  # fixed: ANTHROPIC_BASE_URL in the environment must not redirect the key
PROBE_MAX_TOKENS = 16
PROBE_PROMPT = "Reply with the single word OK."
CREDIT_MARKERS = ("credit balance", "usage limit", "spend limit")


def _error_text(exc: anthropic.APIStatusError) -> str:
    body = exc.body if isinstance(exc.body, dict) else {}
    error = body.get("error") if isinstance(body.get("error"), dict) else {}
    return str(error.get("message", "")).lower()


def classify(exc: Exception) -> ProviderError:
    """Map an SDK exception to a ProviderError with a fixed message (no SDK text is copied)."""
    if isinstance(exc, anthropic.APITimeoutError):
        return ProviderError("timeout")
    if isinstance(exc, anthropic.APIConnectionError):
        return connection_failure(exc.__cause__)  # the SDK wraps the transport's own exception
    if not isinstance(exc, anthropic.APIStatusError):
        return connection_failure(exc)
    status = exc.status_code
    retry_after = _retry_after(exc.response)
    if status == 401:
        return ProviderError("invalid_key")
    if status == 403:
        return ProviderError("invalid_key", status="org_not_allowed")
    if status == 402 or (status == 400 and any(m in _error_text(exc) for m in CREDIT_MARKERS)):
        return ProviderError("no_credit")
    if status == 429:
        return ProviderError("rate_limited", retry_after=retry_after)
    if status >= 500:  # 500, 504 and 529 overloaded
        return ProviderError("overloaded", retry_after=retry_after)
    return ProviderError("bad_output", "the provider rejected the request as invalid")


def _retry_after(response: httpx2.Response) -> float | None:
    try:
        return float(response.headers.get("retry-after", ""))
    except ValueError:
        return None


class AnthropicProvider(BaseProvider):
    id = "anthropic"
    secret_name: SecretName = "ai:anthropic"
    host = HOST

    def __init__(self, *, transport: httpx2.AsyncBaseTransport | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._transport = transport

    @asynccontextmanager
    async def _session(self, secret: KeyHolder | None, timeout_s: float) -> AsyncIterator[anthropic.AsyncAnthropic]:
        """Our own HTTP client: no redirects (a redirect target must never see the key) and no proxy or CA
        settings from the environment. The base URL is a constant; retries and backoff are ours."""
        async with httpx2.AsyncClient(transport=self._transport, follow_redirects=False, trust_env=False,
                                      timeout=timeout_s) as http:
            yield anthropic.AsyncAnthropic(api_key=secret.get() if secret else None, base_url=BASE_URL,
                                           max_retries=0, timeout=timeout_s, http_client=http)

    async def _guarded(self, secret: KeyHolder | None, timeout_s: float, work: Callable[[Any], Awaitable[Any]]) -> Any:
        """Runs `work(client)`; an SDK failure comes back as a classified ProviderError value, not an exception,
        so the raised error carries no SDK traceback, request headers or key-holding frames."""
        try:
            async with self._session(secret, timeout_s) as client:
                return await work(client)
        except Exception as exc:
            return classify(exc)

    def build_request(self, model: str, req: LLMRequest, prepared: Prepared, schema: dict[str, Any],
                      repair: Repair | None) -> dict[str, Any]:
        catalog = load_catalog()
        system: list[dict[str, Any]] = [{"type": "text", "text": prepared.system}]
        system += [{"type": "text", "text": block} for block in prepared.prefix_blocks]
        system[-1]["cache_control"] = {"type": "ephemeral"}  # stable prefix: instructions + rubric + profile
        user_blocks: list[dict[str, Any]] = [{"type": "text", "text": prepared.user_text}]
        if repair is not None:  # one user turn: no assistant echo of the rejected output
            user_blocks.append({"type": "text", "text": repair_text(repair)})
        messages: list[dict[str, Any]] = [{"role": "user", "content": user_blocks}]
        output_config: dict[str, Any] = {"format": {"type": "json_schema", "schema": transform_schema(schema)}}
        if catalog.supports_effort(model):
            output_config["effort"] = catalog.default_effort(req.tier)
        return {
            "model": model,
            "max_tokens": req.max_output_tokens + catalog.thinking_headroom(model, req.tier),
            "system": system,
            "messages": messages,
            "output_config": output_config,
        }

    async def _send(self, secret: KeyHolder | None, model: str, req: LLMRequest, prepared: Prepared,
                    schema: dict[str, Any], repair: Repair | None) -> Reply:
        params = self.build_request(model, req, prepared, schema, repair)

        async def work(client: anthropic.AsyncAnthropic) -> anthropic.types.Message:
            return await client.messages.create(**params)

        outcome = await self._guarded(secret, req.timeout_s, work)
        if isinstance(outcome, ProviderError):
            raise outcome
        return _reply(outcome)

    async def _probe(self, secret: KeyHolder | None, model: str) -> list[str]:
        async def work(client: anthropic.AsyncAnthropic) -> list[str]:
            await client.messages.create(model=model, max_tokens=PROBE_MAX_TOKENS,
                                         messages=[{"role": "user", "content": PROBE_PROMPT}])
            page = await client.models.list(limit=100)
            return sorted(item.id for item in page.data)

        outcome = await self._guarded(secret, 30, work)
        if isinstance(outcome, ProviderError):
            raise outcome
        return outcome


def _reply(message: anthropic.types.Message) -> Reply:
    usage = message.usage
    counted = Usage(
        input_tokens=usage.input_tokens,
        cache_write_tokens=usage.cache_creation_input_tokens or 0,
        cache_read_tokens=usage.cache_read_input_tokens or 0,
        output_tokens=usage.output_tokens,
    )
    text = "".join(block.text for block in message.content if block.type == "text")
    return Reply(text=text, usage=counted, truncated=message.stop_reason == "max_tokens",
                 refused=message.stop_reason == "refusal")
