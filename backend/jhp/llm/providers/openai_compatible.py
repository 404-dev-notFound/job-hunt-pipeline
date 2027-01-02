"""User-configured Chat Completions with schema validation and one repair in BaseProvider."""
from __future__ import annotations

import json
import math
from typing import Any
from urllib.parse import urlsplit

import httpx
from contracts.compatible import api_origin, is_local_api_host, normalize_api_base
from contracts.models import SecretName
from contracts.ports import LLMRequest

from jhp.llm.catalog import OPENROUTER_BASE, Usage
from jhp.llm.errors import ProviderError, connection_failure, request_rejected
from jhp.llm.providers.base import BaseProvider, KeyHolder, Prepared, Repair, Reply, repair_text


MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class OpenAiCompatibleProvider(BaseProvider):
    id = "openai_compatible"
    secret_name: SecretName = "ai:openai_compatible"
    repeats_cut_off_answers = True

    def __init__(self, *, base_url: str, transport: httpx.AsyncBaseTransport | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._base = normalize_api_base(base_url)
        self.pricing_base = self._base
        self.host = urlsplit(self._base).hostname or ""
        self._transport = transport
        self._format_index = 0

    def _read_secret(self) -> KeyHolder | None:
        stored = self._secrets.get(self.secret_name) if self._secrets else None
        if stored is not None:
            origin, _, value = stored.partition("\n")
            if origin == api_origin(self._base) and value:
                return KeyHolder(value)
        if is_local_api_host(self.host) and stored is None:
            return None
        raise ProviderError("invalid_key", "save a key for this API host")

    async def _send(self, secret: KeyHolder | None, model: str, req: LLMRequest, prepared: Prepared,
                    schema: dict[str, Any], repair: Repair | None) -> Reply:
        system = "\n\n".join([prepared.system, *prepared.prefix_blocks])
        schema_text = json.dumps(schema, ensure_ascii=True, separators=(",", ":"))
        messages = [
            {"role": "system", "content": f"{system}\n\nRequired JSON Schema:\n{schema_text}"},
            {"role": "user", "content": prepared.user_text if repair is None
             else f"{prepared.user_text}\n\n{repair_text(repair)}"},
        ]
        formats = [
            {"type": "json_schema", "json_schema": {"name": "job_hunt_output", "schema": schema}},
            {"type": "json_object"},
            None,
        ]
        return await self._chat(secret, model, messages, req.max_output_tokens, req.timeout_s, formats)

    async def _probe(self, secret: KeyHolder | None, model: str) -> list[str]:
        reply = await self._chat(secret, model, [{"role": "user", "content": "Reply with the single word OK."}],
                                 16, 30, [None])
        if reply.refused:
            raise ProviderError("bad_output")
        return [model]

    async def _chat(self, secret: KeyHolder | None, model: str, messages: list[dict[str, str]],
                    limit: int, timeout: float, formats: list[dict[str, Any] | None]) -> Reply:
        headers = {"Authorization": f"Bearer {secret.get()}"} if secret is not None else {}
        token_field = "max_completion_tokens" if self.host == "api.openai.com" else "max_tokens"
        payload = {"model": model, "messages": messages, token_field: limit, "stream": False}
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=timeout, follow_redirects=False,
                                         trust_env=False) as client:
                start = self._format_index if len(formats) > 1 else 0
                for index, response_format in enumerate(formats[start:], start):
                    options = {"response_format": response_format} if response_format is not None else {}
                    async with client.stream("POST", f"{self._base}/chat/completions", json={**payload, **options},
                                             headers=headers) as response:
                        if response.status_code in {400, 422} and response_format is not None:
                            continue  # Some servers support only JSON mode or prompt-directed JSON.
                        _check_status(response)
                        if len(formats) > 1:
                            self._format_index = index
                        body = bytearray()
                        async for chunk in response.aiter_bytes(chunk_size=65536):
                            if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                                raise ProviderError("bad_output", maybe_billed=True)
                            body.extend(chunk)
                        return _parse_reply(json.loads(body), messages, limit, self._base)
                raise request_rejected()
        except httpx.TimeoutException:
            raise ProviderError("timeout") from None
        except httpx.RequestError as exc:
            raise connection_failure(exc) from None
        except (ValueError, TypeError, KeyError, IndexError, AttributeError):
            raise ProviderError("bad_output", maybe_billed=True) from None


def _check_status(response: httpx.Response) -> None:
    status = response.status_code
    if 200 <= status < 300:
        return
    if status in {401, 403}:
        raise ProviderError("invalid_key")
    if status == 402:
        raise ProviderError("no_credit")
    if status == 429:
        raise ProviderError("rate_limited")
    if status >= 500:
        raise ProviderError("overloaded")
    raise request_rejected()


def _parse_reply(data: dict, messages: list[dict[str, str]], limit: int, base_url: str | None = None) -> Reply:
    choice = data["choices"][0]
    message = choice["message"]
    content = message.get("content")
    usage = data.get("usage") or {}
    prompt = _count(usage.get("prompt_tokens"), sum(len(m["content"].encode()) for m in messages))
    output = _count(usage.get("completion_tokens"), limit)
    details = usage.get("prompt_tokens_details") or {}
    cached = min(prompt, _count(details.get("cached_tokens"), 0))
    cost = usage.get("cost")
    reported = None
    if (base_url == OPENROUTER_BASE and type(cost) in (int, float) and 0 <= cost < 1e100 and math.isfinite(cost)
            and all(_count(usage.get(key), -1) >= 0 for key in ("prompt_tokens", "completion_tokens"))):
        reported = float(cost)
    return Reply(content if isinstance(content, str) else "", Usage(input_tokens=prompt - cached,
                 output_tokens=output, cache_read_tokens=cached), truncated=choice.get("finish_reason") == "length",
                 reported_usd=reported, refused=bool(message.get("refusal")) or choice.get("finish_reason") == "content_filter")


def _count(value: object, fallback: int) -> int:
    return value if type(value) is int and value >= 0 else fallback
