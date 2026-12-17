"""Gemini adapter (google-genai): JSON-schema response, tool-less, key via SecretStore only.

Note for users (shown in the wizard): on the Gemini free tier Google may use prompts to improve its
products, which includes CV text.
"""
from __future__ import annotations

from typing import Any

import httpx
from contracts.models import SecretName, Tier
from contracts.ports import LLMRequest
from google import genai
from google.genai import errors, types

from jhp.llm.catalog import Usage
from jhp.llm.errors import ProviderError
from jhp.llm.providers.base import REPAIR_PROMPT, BaseProvider, Prepared, Reply, Repair
from jhp.llm.redact import redact

HOST = "generativelanguage.googleapis.com"
BASE_URL = f"https://{HOST}/"  # fixed: GOOGLE_GEMINI_BASE_URL in the environment must not redirect the key
PROBE_TOKENS = 16
PROBE_PROMPT = "Reply with the single word OK."
THINKING_LEVEL = {Tier.TRIAGE: "LOW", Tier.SCORE: "MEDIUM", Tier.TAILOR: "MEDIUM"}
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


def classify(exc: Exception) -> ProviderError:
    if isinstance(exc, httpx.TimeoutException):
        return ProviderError("timeout")
    if isinstance(exc, errors.APIError):
        code = int(exc.code or 0)
        text = str(getattr(exc, "message", "") or "").lower()
        if code in (401,) or (code == 400 and "api key" in text):
            return ProviderError("invalid_key")
        if code == 403:
            return ProviderError("invalid_key", status="org_not_allowed")
        if code == 429:
            return ProviderError("rate_limited")
        if code >= 500:
            return ProviderError("overloaded")
        return ProviderError("bad_output", "the provider rejected the request as invalid")
    return ProviderError("network")


class GeminiProvider(BaseProvider):
    id = "gemini"
    secret_name: SecretName = "ai:gemini"
    host = HOST

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._transport = transport

    def _client(self, secret: str | None, timeout_s: float) -> genai.Client:
        http_client = httpx.AsyncClient(transport=self._transport, timeout=timeout_s) if self._transport else None
        options = types.HttpOptions(
            httpx_async_client=http_client, base_url=BASE_URL, timeout=int(timeout_s * 1000),
            retry_options=types.HttpRetryOptions(attempts=1),  # retries and backoff are ours
        )
        return genai.Client(api_key=secret, http_options=options)

    def build_config(self, req: LLMRequest, prepared: Prepared, schema: dict[str, Any]) -> types.GenerateContentConfig:
        system = "\n\n".join([prepared.system, *prepared.prefix_blocks])
        return types.GenerateContentConfig(
            system_instruction=system, max_output_tokens=req.max_output_tokens, temperature=0,
            response_mime_type="application/json", response_json_schema=inline_refs(schema),
            thinking_config=types.ThinkingConfig(thinking_level=THINKING_LEVEL[req.tier]),
        )

    def build_contents(self, prepared: Prepared, repair: Repair | None) -> list[types.Content]:
        def turn(role: str, text: str) -> types.Content:
            return types.Content(role=role, parts=[types.Part(text=text)])

        contents = [turn("user", prepared.user_text)]
        if repair is not None:
            contents += [turn("model", repair.bad_text or "(empty reply)"),
                         turn("user", REPAIR_PROMPT.format(issues=redact(repair.issues)))]
        return contents

    async def _send(self, secret: str | None, model: str, req: LLMRequest, prepared: Prepared,
                    schema: dict[str, Any], repair: Repair | None) -> Reply:
        try:
            client = self._client(secret, req.timeout_s)
            response = await client.aio.models.generate_content(
                model=model, contents=self.build_contents(prepared, repair),
                config=self.build_config(req, prepared, schema),
            )
        except Exception as exc:
            raise classify(exc) from None
        return _reply(response)

    async def _probe(self, secret: str | None, model: str) -> list[str]:
        try:
            client = self._client(secret, 30)
            await client.aio.models.generate_content(
                model=model, contents=PROBE_PROMPT,
                config=types.GenerateContentConfig(max_output_tokens=PROBE_TOKENS),
            )
            pager = await client.aio.models.list()
            return sorted([str(m.name).removeprefix("models/") async for m in pager])
        except Exception as exc:
            raise classify(exc) from None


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
