"""EXPERIMENTAL claude CLI provider: talks to the claude bridge program on the host (docs/CLAUDE_BRIDGE.md), which runs the user's own logged-in
`claude -p` with no tools, no MCP servers, no hooks, no plugins and a scrubbed environment.

Off by default. Nothing here reads, stores or forwards a Claude login: the only secret is the bridge's one-time
bearer token (SecretStore name `claude_bridge_token`). The bridge URL comes from JHP_CLAUDE_BRIDGE_URL (operator
environment, set by compose.claude-bridge.yml), never from user-editable settings, and only loopback,
host.docker.internal and host-gateway are accepted. Calls are counted and tokens are counted when reported; the
CLI's dollar figure is notional and is never booked as spend (catalog prices for this provider are zero).
"""
from __future__ import annotations

import json
import os
from typing import Any
from urllib.parse import urlsplit

import httpx
from contracts.models import SecretName, Tier
from contracts.ports import LLMRequest, TestResult

from jhp.llm.attempts import begin_attempt
from jhp.llm.catalog import Usage
from jhp.llm.errors import ProviderError
from jhp.llm.providers.base import BaseProvider, KeyHolder, Prepared, Reply, Repair, repair_text

URL_ENV = "JHP_CLAUDE_BRIDGE_URL"
ALLOWED_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "host.docker.internal", "host-gateway"})
CONNECT_TIMEOUT_S = 3.0
STATUS_TIMEOUT_S = 35.0  # the bridge runs `claude auth status` (up to 30 s) before it answers
DEADLINE_MARGIN_S = 5  # the bridge must give up (and kill claude) this long before the app does
MIN_DEADLINE_S = 5
MAX_BRIDGE_SCHEMA_BYTES = 16 * 1024  # the bridge refuses bigger schemas (they travel in an argv element)
MAX_REPLY_BYTES = 1_048_576
NOT_LOGGED_IN_HELP = "the claude CLI on the host is not logged in: run `claude` once on the host and log in"
BRIDGE_DOWN_HELP = "the claude bridge is not reachable: start the claude bridge on the host (see docs/CLAUDE_BRIDGE.md) and use compose.claude-bridge.yml"
TOKEN_HELP = "the bridge rejected the token: restart the bridge and paste its new token in Settings"


def bridge_url_from_env(environ: dict[str, str] | None = None) -> str | None:
    """Validated base URL, None when the bridge is off. Strict: http, one of the allowed hosts, an explicit port,
    no credentials, no path, query or fragment."""
    raw = ((os.environ if environ is None else environ).get(URL_ENV) or "").strip()
    return validate_bridge_url(raw) if raw else None


def validate_bridge_url(raw: str) -> str:
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        raise ValueError(f"{URL_ENV} is not a valid URL") from None
    if parts.scheme != "http" or parts.hostname not in ALLOWED_HOSTS or port is None or parts.username or parts.password:
        raise ValueError(f"{URL_ENV} must be http://<127.0.0.1|localhost|host.docker.internal|host-gateway>:<port>")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ValueError(f"{URL_ENV} must not contain a path, query or fragment")
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    return f"http://{host}:{port}"


def inline_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """A self-contained schema: $ref resolved in place, $defs and titles dropped (smaller, and free of 2019+ keywords
    that a draft-07 validator may reject)."""
    defs: dict[str, Any] = schema.get("$defs", {})

    def walk(node: Any, depth: int = 0) -> Any:
        if depth > 40:
            raise ProviderError("bad_output", "the output schema nests too deeply for the bridge")
        if isinstance(node, list):
            return [walk(item, depth + 1) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            name = str(node["$ref"]).rsplit("/", 1)[-1]
            if name not in defs:
                raise ProviderError("bad_output", "the output schema has an unknown reference")
            return walk(defs[name], depth + 1)
        return {k: walk(v, depth + 1) for k, v in node.items() if k not in ("$defs", "title")}

    flat: dict[str, Any] = walk({k: v for k, v in schema.items() if k != "$defs"})
    return flat


def classify_failure(status: int, data: Any) -> ProviderError:
    """Bridge answer -> ProviderError. Only the error kind is read; the bridge's text is never copied."""
    kind = data.get("error_kind") if isinstance(data, dict) else None
    if kind == "rate_limited" or status == 429:
        return ProviderError("rate_limited", "the Claude subscription usage limit was reached or Claude is busy")
    if kind == "not_logged_in":
        return ProviderError("invalid_key", NOT_LOGGED_IN_HELP)
    if kind == "timeout" or status == 504:
        return ProviderError("timeout")
    if kind == "busy" or status == 503:
        return ProviderError("overloaded", "the claude bridge is busy with other requests")
    if kind == "bad_output":
        return ProviderError("bad_output", "the claude CLI returned something that is not usable")
    if kind == "unauthorized" or status == 401:
        return ProviderError("invalid_key", TOKEN_HELP)
    if kind in ("browser_request", "unknown_host") or status in (403, 421):
        return ProviderError("network", "the claude bridge refused the request (check JHP_CLAUDE_BRIDGE_URL)")
    if kind == "bad_request" or status in (400, 413, 415):
        return ProviderError("bad_output", "the claude bridge rejected the request as invalid")
    return ProviderError("network", "the claude bridge could not run the claude CLI")


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def reply_from(data: Any) -> Reply:
    if not isinstance(data, dict) or data.get("ok") is not True:
        raise ProviderError("bad_output", "the claude bridge sent an unexpected answer")
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    counted = Usage(input_tokens=_count(usage.get("input_tokens")), cache_write_tokens=_count(usage.get("cache_write_tokens")),
                    cache_read_tokens=_count(usage.get("cache_read_tokens")), output_tokens=_count(usage.get("output_tokens")))
    structured = data.get("structured")
    text = json.dumps(structured) if isinstance(structured, dict) else str(data.get("text") or "")
    return Reply(text=text, usage=counted)


class ClaudeCliProvider(BaseProvider):
    id = "claude_cli"
    secret_name: SecretName = "claude_bridge_token"
    allowed_tiers = frozenset(Tier)

    def __init__(self, *, base_url: str | None = None, transport: httpx.AsyncBaseTransport | None = None,
                 require_gate: bool = True, **kwargs: Any) -> None:
        # No automatic retries: every retry would start another claude run on the user's subscription. A failed or
        # timed-out call is reported once; only the single repair call (also counted) follows an unusable answer.
        kwargs.setdefault("max_retries", 0)
        super().__init__(**kwargs)
        self._require_gate = require_gate
        self._base_url = validate_bridge_url(base_url) if base_url else bridge_url_from_env()
        self.host = urlsplit(self._base_url).hostname or "" if self._base_url else ""
        self._transport = transport

    def build_request(self, model: str, req: LLMRequest, prepared: Prepared, schema: dict[str, Any],
                      repair: Repair | None) -> dict[str, Any]:
        system = "\n\n".join([prepared.system, *prepared.prefix_blocks])
        user = prepared.user_text if repair is None else f"{prepared.user_text}\n\n{repair_text(repair)}"
        flat = inline_schema(schema)
        if len(str(flat).encode("utf-8")) > MAX_BRIDGE_SCHEMA_BYTES:
            raise ProviderError("bad_output", "the output schema is too large for the claude bridge")
        deadline = max(MIN_DEADLINE_S, int(req.timeout_s) - DEADLINE_MARGIN_S)  # shorter than the app's own timeout
        return {"system": system, "user": user, "json_schema": flat, "max_output_tokens": req.max_output_tokens,
                "model_tier": req.tier.value, "deadline_s": deadline}

    def _client(self, secret: KeyHolder, timeout_s: float) -> httpx.AsyncClient:
        """Our own client: no redirects (a redirect target must never see the token), no environment proxies or CAs."""
        return httpx.AsyncClient(base_url=self._base_url or "", transport=self._transport, follow_redirects=False,
                                 trust_env=False, headers={"Authorization": f"Bearer {secret.get()}"},
                                 timeout=httpx.Timeout(timeout_s, connect=CONNECT_TIMEOUT_S))

    def _require_url(self) -> None:
        if not self._base_url:
            raise ProviderError("network", BRIDGE_DOWN_HELP)

    async def _call(self, secret: KeyHolder | None, method: str, path: str, timeout_s: float,
                    payload: dict[str, Any] | None = None) -> Any:
        """One bridge request; returns parsed JSON of a 2xx answer or a ProviderError VALUE (never raised in here, so
        the raised error carries no httpx frames or token-holding locals)."""
        self._require_url()
        assert secret is not None  # secret_name is set, so _read_secret always returns a holder
        data: Any = None
        try:
            async with self._client(secret, timeout_s) as client:
                response = await client.request(method, path, json=payload)
                if len(response.content) > MAX_REPLY_BYTES:
                    return ProviderError("bad_output", "the claude bridge answer is too large")
                try:
                    data = response.json()
                except ValueError:
                    data = None
                status = response.status_code
        except httpx.TimeoutException:
            return ProviderError("timeout")
        except httpx.HTTPError:
            return ProviderError("network", BRIDGE_DOWN_HELP)
        return data if 200 <= status < 300 else classify_failure(status, data)

    async def _send(self, secret: KeyHolder | None, model: str, req: LLMRequest, prepared: Prepared,
                    schema: dict[str, Any], repair: Repair | None) -> Reply:
        self._require_url()  # nothing is counted when no request can be made
        payload = self.build_request(model, req, prepared, schema, repair)
        if self._require_gate:
            begin_attempt()  # counted BEFORE it is sent, and counted even if it then fails or times out
        outcome = await self._call(secret, "POST", "/v1/complete", req.timeout_s, payload)
        if isinstance(outcome, ProviderError):
            raise outcome
        return reply_from(outcome)

    async def _probe(self, secret: KeyHolder | None, model: str) -> list[str]:
        """Status only: no model call, so no quota is used. Models are the tier aliases the bridge maps."""
        outcome = await self._call(secret, "GET", "/v1/status", STATUS_TIMEOUT_S)
        if isinstance(outcome, ProviderError):
            raise outcome
        if not isinstance(outcome, dict) or outcome.get("logged_in") is not True:
            raise ProviderError("invalid_key", NOT_LOGGED_IN_HELP)
        return [self._models[tier] for tier in Tier]

    def _read_secret(self) -> KeyHolder | None:
        token = self._secrets.get(self.secret_name) if self._secrets else None
        if not token:
            raise ProviderError("invalid_key", "no bridge token is stored: paste the token the bridge printed in Settings")
        return KeyHolder(token)

    async def test_connection(self) -> TestResult:
        """Bridge reachable, token accepted, claude logged in. Failure text is one of the fixed messages above."""
        secret = None
        try:
            secret = self._read_secret()
            models = await self._attempt(self._probe(secret, self.model_for(Tier.TRIAGE)), "test")
        except ProviderError as exc:
            return TestResult(ok=False, status=exc.status or "network", models=[], detail=str(exc))
        finally:
            if secret is not None:
                secret.clear()
        return TestResult(ok=True, status="ok", models=models, detail=None)
