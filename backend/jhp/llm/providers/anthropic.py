"""Anthropic adapter: Messages API, structured outputs via output_config.format, tool-less, prompt caching.

Verified against the official Claude API docs (2026-12): no `tools`, no `tool_choice` (forced tool use
400s on Sonnet 5.5 and Opus 5.5), no `thinking` parameter (it cannot be disabled on those models; depth
is controlled with output_config.effort), refusals arrive as stop_reason "refusal".
"""
from __future__ import annotations

from typing import Any

import anthropic
import httpx2
from anthropic import transform_schema
from contracts.models import SecretName
from contracts.ports import LLMRequest

from jhp.llm.catalog import Usage, load_catalog
from jhp.llm.errors import ProviderError
from jhp.llm.providers.base import REPAIR_PROMPT, BaseProvider, Prepared, Reply, Repair
from jhp.llm.redact import redact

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
        return ProviderError("network")
    if not isinstance(exc, anthropic.APIStatusError):
        return ProviderError("network")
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

    def _client(self, secret: str | None, timeout_s: float) -> anthropic.AsyncAnthropic:
        http_client = httpx2.AsyncClient(transport=self._transport, timeout=timeout_s) if self._transport else None
        # max_retries=0: retries, backoff and the circuit breaker are ours; the base URL is a constant.
        return anthropic.AsyncAnthropic(api_key=secret, base_url=BASE_URL, max_retries=0, timeout=timeout_s,
                                        http_client=http_client)

    def build_request(self, model: str, req: LLMRequest, prepared: Prepared, schema: dict[str, Any],
                      repair: Repair | None) -> dict[str, Any]:
        catalog = load_catalog()
        system: list[dict[str, Any]] = [{"type": "text", "text": prepared.system}]
        system += [{"type": "text", "text": block} for block in prepared.prefix_blocks]
        system[-1]["cache_control"] = {"type": "ephemeral"}  # stable prefix: instructions + rubric + profile
        messages: list[dict[str, Any]] = [{"role": "user", "content": [{"type": "text", "text": prepared.user_text}]}]
        if repair is not None:
            messages += [
                {"role": "assistant", "content": [{"type": "text", "text": repair.bad_text or "(empty reply)"}]},
                {"role": "user", "content": [{"type": "text", "text": _repair_text(repair)}]},
            ]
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

    async def _send(self, secret: str | None, model: str, req: LLMRequest, prepared: Prepared,
                    schema: dict[str, Any], repair: Repair | None) -> Reply:
        params = self.build_request(model, req, prepared, schema, repair)
        try:
            async with self._client(secret, req.timeout_s) as client:
                message = await client.messages.create(**params)
        except Exception as exc:
            raise classify(exc) from None
        return _reply(message)

    async def _probe(self, secret: str | None, model: str) -> list[str]:
        try:
            async with self._client(secret, 30) as client:
                await client.messages.create(
                    model=model, max_tokens=PROBE_MAX_TOKENS,
                    messages=[{"role": "user", "content": PROBE_PROMPT}],
                )
                page = await client.models.list(limit=100)
                return sorted(item.id for item in page.data)
        except Exception as exc:
            raise classify(exc) from None


def _repair_text(repair: Repair) -> str:
    return REPAIR_PROMPT.format(issues=redact(repair.issues))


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
