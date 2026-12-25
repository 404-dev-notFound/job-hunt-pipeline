"""Gemini adapter (google-genai): JSON-schema response, tool-less, key via SecretStore only.

Note for users (shown in the wizard): on the Gemini free tier Google may use prompts to improve its
products, which includes CV text.
"""
from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

import httpx
from contracts.models import SecretName
from contracts.ports import LLMRequest
from google import genai
from google.genai import errors, types

from jhp.llm.catalog import Usage, load_catalog
from jhp.llm.errors import NEVER_SENT, ProviderError, connection_failure, request_rejected
from jhp.llm.governor import pacific_midnights, quota_exhausted
from jhp.llm.pacing import GEMINI_MAX_CONCURRENT, GEMINI_MIN_SPACING_S, CallPolicy, Pacer, gemini_policy
from jhp.llm.providers.base import BaseProvider, KeyHolder, Prepared, Reply, Repair, repair_text
from jhp.llm.redact import redact

log = logging.getLogger("jhp.llm")
HOST = "generativelanguage.googleapis.com"
BASE_URL = f"https://{HOST}/"  # fixed: GOOGLE_GEMINI_BASE_URL in the environment must not redirect the key
PROBE_TOKENS = 16
PROBE_PROMPT = "Reply with the single word OK."
MAX_LOGGED_MESSAGE = 160
# Only the evaluation weighs evidence. Copying facts out of a CV needs no reasoning: at LOW one CV used 11,612 tokens for
# thoughts and its answer was cut off. Everything else: LOW.
THINKING = {"evaluate": "MEDIUM", "parse_cv": "MINIMAL"}
BLOCKED_FINISH = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION", "IMAGE_SAFETY"}


def inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Resolve local $ref/$defs (the Gemini response schema is simplest without them) and drop titles/defaults."""
    defs = schema.get("$defs", {})

    def walk(node: Any, depth: int = 0) -> Any:
        if depth > 20:
            raise ValueError("schema nesting too deep")
        if isinstance(node, list):
            return [walk(item, depth + 1) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return walk(defs[node["$ref"].rsplit("/", 1)[-1]], depth + 1)
        return {k: walk(v, depth + 1) for k, v in node.items() if k not in ("$defs", "title", "default")}

    return walk({k: v for k, v in schema.items() if k != "$defs"})


# Gemini compiles the schema into a state machine and answers 400 ("too many states for serving") when it grows too big: a
# bounded array repeats its item schema once per position, so 300 facts x 20 pairs could never be served. parse_output()
# still enforces every one of these limits on the answer.
STATE_KEYWORDS = frozenset({"minItems", "maxItems", "minLength", "maxLength", "pattern"})


def response_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """The schema as Gemini gets it: local references inlined, size and pattern limits left out."""

    def walk(node: Any) -> Any:
        if isinstance(node, list):
            return [walk(item) for item in node]
        if not isinstance(node, dict):
            return node
        return {k: {name: walk(sub) for name, sub in v.items()} if k == "properties" else walk(v)
                for k, v in node.items() if k not in STATE_KEYWORDS}

    return walk(inline_refs(schema))


def thinking_level(req: LLMRequest, model: str, repair: Repair | None = None) -> str:
    """Only levels the model accepts (gemini-3.8-flash answers `minimal` with an error). After an answer that was cut off:
    the lowest one, because thinking counts as output."""
    levels = load_catalog().thinking_levels(model)
    wanted = THINKING.get(req.prompt_name, "LOW")
    return levels[0] if wanted not in levels or (repair is not None and repair.cut_off) else wanted


def _log_rejection(status: int, message: str) -> None:
    """Provider text is logged only when it is about our schema: any other message may quote the request (CV text)."""
    detail = redact(message)[:MAX_LOGGED_MESSAGE] if "schema" in message.lower() else "not shown: it may quote the request"
    log.error("gemini rejected a request of this app http=%d message=%s", status, detail)


def _details(exc: errors.APIError) -> list[dict[str, Any]]:
    body = exc.details if isinstance(exc.details, dict) else {}
    inner = body.get("error", body)
    details = inner.get("details") if isinstance(inner, dict) else None
    return [d for d in details if isinstance(d, dict)] if isinstance(details, list) else []


def _day_is_used_up(exc: errors.APIError) -> bool:
    """A QuotaFailure detail names the limit that was hit, for example GenerateRequestsPerDayPerProjectPerModel-FreeTier."""
    return any("perday" in str(v).lower() for d in _details(exc) for v in d.get("violations") or [])


def _retry_after(exc: errors.APIError) -> float | None:
    """Seconds from the Retry-After header or from the RetryInfo detail ("34s") Google puts in the error body."""
    found = [getattr(getattr(exc, "response", None), "headers", {}).get("retry-after")]
    found += [d.get("retryDelay") for d in _details(exc)]
    for value in found:
        match = re.fullmatch(r"(\d{1,6}(?:\.\d+)?)s?", str(value or ""))
        if match:
            return float(match.group(1))
    return None


def classify(exc: Exception) -> ProviderError:
    if isinstance(exc, httpx.TimeoutException) and type(exc).__name__ not in NEVER_SENT:
        return ProviderError("timeout")
    if isinstance(exc, errors.APIError):
        code = int(exc.code or 0)
        text = str(getattr(exc, "message", "") or "").lower()
        if code in (401,) or (code == 400 and "api key" in text):
            return ProviderError("invalid_key")
        if code == 403:
            return ProviderError("invalid_key", status="org_not_allowed")
        if code == 429:
            if _day_is_used_up(exc):
                return quota_exhausted(pacific_midnights(datetime.now(timezone.utc))[1])
            return ProviderError("rate_limited", retry_after=_retry_after(exc))
        if code >= 500:
            return ProviderError("overloaded", retry_after=_retry_after(exc), unanswered=code == 504)
        _log_rejection(code, str(exc.message or ""))
        return request_rejected()
    return connection_failure(exc)


class GeminiProvider(BaseProvider):
    id = "gemini"
    secret_name: SecretName = "ai:gemini"
    host = HOST
    repeats_cut_off_answers = True

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._transport = transport
        self._pacer = self._pacer or Pacer(GEMINI_MAX_CONCURRENT, GEMINI_MIN_SPACING_S, self._clock, self._sleep)

    def _policy(self, req: LLMRequest) -> CallPolicy:
        return gemini_policy(req.prompt_name)

    @asynccontextmanager
    async def _session(self, secret: KeyHolder | None, timeout_s: float) -> AsyncIterator[genai.Client]:
        """Our own HTTP client: no redirects (x-goog-api-key would follow one), no environment proxy/CA settings,
        constant base URL, Gemini API (never Vertex, whatever GOOGLE_GENAI_USE_VERTEXAI says)."""
        async with httpx.AsyncClient(transport=self._transport, follow_redirects=False, trust_env=False,
                                     timeout=timeout_s) as http:
            options = types.HttpOptions(
                httpx_async_client=http, base_url=BASE_URL, timeout=int(timeout_s * 1000),
                retry_options=types.HttpRetryOptions(attempts=1),  # retries and backoff are ours
            )
            yield genai.Client(api_key=secret.get() if secret else None, vertexai=False, http_options=options)

    async def _guarded(self, secret: KeyHolder | None, timeout_s: float, work: Callable[[Any], Awaitable[Any]]) -> Any:
        """Runs `work(client)`; failures return as a classified ProviderError value (no SDK traceback is carried)."""
        try:
            async with self._session(secret, timeout_s) as client:
                return await work(client)
        except Exception as exc:
            return classify(exc)

    def build_config(self, model: str, req: LLMRequest, prepared: Prepared,
                     schema: dict[str, Any], repair: Repair | None = None) -> types.GenerateContentConfig:
        """max_output_tokens includes thinking tokens on Gemini 3, so thinking headroom is added to the request cap."""
        system = "\n\n".join([prepared.system, *prepared.prefix_blocks])
        return types.GenerateContentConfig(
            system_instruction=system, max_output_tokens=req.max_output_tokens + load_catalog().thinking_headroom(model, req.tier),
            temperature=0,
            response_mime_type="application/json", response_json_schema=response_schema(schema),
            thinking_config=types.ThinkingConfig(thinking_level=thinking_level(req, model, repair)),
        )

    def build_contents(self, prepared: Prepared, repair: Repair | None) -> list[types.Content]:
        parts = [types.Part(text=prepared.user_text)]
        if repair is not None:  # one user turn: no model echo of the rejected output
            parts.append(types.Part(text=repair_text(repair)))
        return [types.Content(role="user", parts=parts)]

    async def _send(self, secret: KeyHolder | None, model: str, req: LLMRequest, prepared: Prepared,
                    schema: dict[str, Any], repair: Repair | None) -> Reply:
        contents, config = self.build_contents(prepared, repair), self.build_config(model, req, prepared, schema, repair)

        async def work(client: genai.Client) -> types.GenerateContentResponse:
            return await client.aio.models.generate_content(model=model, contents=contents, config=config)

        outcome = await self._guarded(secret, req.timeout_s, work)
        if isinstance(outcome, ProviderError):
            raise outcome
        return _reply(outcome)

    async def _probe(self, secret: KeyHolder | None, model: str) -> list[str]:
        async def work(client: genai.Client) -> list[str]:
            if self._governor is not None:
                self._governor.count(model, "triage")
            await client.aio.models.generate_content(
                model=model, contents=PROBE_PROMPT, config=types.GenerateContentConfig(max_output_tokens=PROBE_TOKENS))
            pager = await client.aio.models.list()
            return sorted([str(m.name).removeprefix("models/") async for m in pager])

        outcome = await self._guarded(secret, 30, work)
        if isinstance(outcome, ProviderError):
            raise outcome
        return outcome


def _reply(response: types.GenerateContentResponse) -> Reply:
    meta = response.usage_metadata
    cached = int(getattr(meta, "cached_content_token_count", 0) or 0)
    prompt = int(getattr(meta, "prompt_token_count", 0) or 0)
    output = int(getattr(meta, "candidates_token_count", 0) or 0) + int(getattr(meta, "thoughts_token_count", 0) or 0)
    usage = Usage(input_tokens=max(prompt - cached, 0), cache_read_tokens=cached, output_tokens=output)
    blocked = response.prompt_feedback is not None and bool(response.prompt_feedback.block_reason)
    candidate = response.candidates[0] if response.candidates else None
    finish = str(getattr(getattr(candidate, "finish_reason", None), "value", getattr(candidate, "finish_reason", "")) or "")
    text = ""
    if candidate is not None and candidate.content and candidate.content.parts:
        text = "".join(p.text for p in candidate.content.parts if p.text and not p.thought)
    return Reply(text=text, usage=usage, truncated=finish == "MAX_TOKENS",
                 refused=blocked or finish in BLOCKED_FINISH or candidate is None)
