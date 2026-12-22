"""Request guards, run before routing on every request (contract A8, LFD 6.1).

Order, each step failing closed:
  1. Host allow-list (DNS-rebinding guard): exactly one Host header, in {127.0.0.1:8765, localhost:8765}.
  2. Body cap: Content-Length and the streamed byte count (413).
  3. Ingest routes (/api/ingest/v1/*): Origin absent (contrib CLI) or exactly chrome-extension://$JHP_EXTENSION_ID.
     An empty JHP_EXTENSION_ID refuses every extension origin. Auth is the ingest bearer token (WP9), not the access token.
  4. Everything else, unsafe methods: `X-App: 1`, an Origin equal to the app's own origin, and a JSON
     (or, for the three upload routes, multipart) Content-Type when a body is present.
  5. Access token on every /api/ route except POST /api/session and the ingest routes. The token is
     derived from master.key, which the scanner never holds: on Docker Desktop the scanner/worker can reach the
     published port through the host gateway and can forge Host/Origin, but cannot forge the token.
Responses get the security headers and never CORS headers (the one exception: the allowed extension origin on ingest).
"""
from __future__ import annotations

import hmac
import json
import logging
import re
from urllib.parse import parse_qsl
from collections.abc import Awaitable, Callable, MutableMapping
from http.cookies import CookieError, SimpleCookie
from typing import Any

from contracts.models import INTEGRATION_NAMES, MAX_INGEST_BODY_BYTES
from jhp.core.config import AppConfig

log = logging.getLogger("jhp.api")
Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
INGEST_PREFIX = "/api/ingest/v1/"
SESSION_PATH = "/api/session"
INTEGRATIONS_PREFIX = "/api/integrations/"
# Gmail OAuth return: a cross-site navigation from Google, so the SameSite=Strict cookie is not sent. This one GET path
# skips the access token only; it authenticates by the server-stored single-use `state` (WP9) and its query is validated
# here: known keys only, each once, with a strict character set and length.
OAUTH_CALLBACK_PATH = "/api/oauth/gmail/callback"
_QUERY_RULES: dict[str, tuple[re.Pattern[str], int]] = {
    "state": (re.compile(r"^[A-Za-z0-9_.~-]+$"), 200),
    "code": (re.compile(r"^[A-Za-z0-9/_.~+=%-]+$"), 2000),
    "error": (re.compile(r"^[A-Za-z0-9_. -]+$"), 200),
    "scope": (re.compile(r"^[A-Za-z0-9_.:/ +%-]+$"), 500),
    "authuser": (re.compile(r"^[0-9]{1,3}$"), 3),
    "prompt": (re.compile(r"^[a-z_ +%]+$"), 50),
    "hd": (re.compile(r"^[A-Za-z0-9.-]+$"), 253),
    "iss": (re.compile(r"^https://accounts\.google\.com$"), 40),
}
_STATE_MIN = 16
_BEARER = re.compile(r"^Bearer jhp_it_[A-Za-z0-9_-]{43}$")
MULTIPART_PATHS = frozenset({"/api/cv/upload", "/api/import/eml", "/api/import/csv"})
ACCESS_HEADER = "x-access-token"
ACCESS_COOKIE = "jhp_access"
MAX_BODY_BYTES = 6 * 1024 * 1024  # CV upload cap is 5 MB plus multipart framing
MAX_JSON_BODY_BYTES = 1024 * 1024

CSP = ("default-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self' data:; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"content-security-policy", CSP.encode("ascii")),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
    (b"cross-origin-resource-policy", b"same-origin"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
)


def _reply(status: int, detail: str, extra: list[tuple[bytes, bytes]] | None = None) -> tuple[int, list, bytes]:
    body = json.dumps({"detail": detail}).encode("ascii")
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode("ascii")), *(extra or [])]
    return status, headers, body


class GuardMiddleware:
    def __init__(self, app: Callable, config: AppConfig) -> None:
        self.app = app
        self.config = config
        self._hosts = frozenset(config.allowed_hosts)
        self._origins = frozenset(config.allowed_origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1008})
            return
        verdict = self._check(scope)
        if verdict is not None:
            await self._send_reply(send, *verdict)
            return
        path = scope["path"]
        cors_origin = self._cors_origin(scope) if path.startswith(INGEST_PREFIX) else None
        if scope["method"] == "OPTIONS" and cors_origin:
            pna = _Headers(scope).first("access-control-request-private-network") == "true"
            await self._send_reply(send, 204, [], b"", cors_origin, preflight=True, pna=pna)
            return
        await self._run(scope, receive, send, _body_limit(path), cors_origin)

    # ------------------------------------------------------------------ checks
    def _check(self, scope: Scope) -> tuple[int, list, bytes] | None:
        headers = _Headers(scope)
        hosts = headers.all("host")
        if len(hosts) != 1 or hosts[0].lower() not in self._hosts:
            return _reply(403, "forbidden host")
        path, method = scope["path"], scope["method"]
        if headers.length_over(_body_limit(path)):
            return _reply(413, "request body too large")
        if path.startswith(INGEST_PREFIX):
            return self._check_ingest(headers, method)
        if method == "GET" and path == OAUTH_CALLBACK_PATH:
            return _check_oauth_query(scope.get("query_string", b""))
        if method not in SAFE_METHODS:
            refused = self._check_csrf(headers, path)
            if refused:
                return refused
        if _is_api(path) and not (method == "POST" and path == SESSION_PATH):
            if not self._token_ok(scope, headers):
                return _reply(401, "access token required")
            if path.startswith(INTEGRATIONS_PREFIX) and path[len(INTEGRATIONS_PREFIX):].split("/")[0] not in INTEGRATION_NAMES:
                return _reply(404, "not found")  # WP9's internal integration rows are not addressable
        return None

    def _check_ingest(self, headers: _Headers, method: str) -> tuple[int, list, bytes] | None:
        origin = headers.first("origin")
        if origin is not None and (self.config.extension_origin is None or origin != self.config.extension_origin):
            return _reply(403, "forbidden origin")
        if method == "POST" and not headers.is_json():
            return _reply(415, "content type must be application/json")
        if method == "POST" and not _BEARER.match(headers.first("authorization") or ""):
            return _reply(401, "ingest token required")  # shape only; WP9 verifies the token hash
        return None

    def _check_csrf(self, headers: _Headers, path: str) -> tuple[int, list, bytes] | None:
        if headers.first("x-app") != "1":
            return _reply(403, "missing X-App header")
        if headers.first("origin") not in self._origins:
            return _reply(403, "forbidden origin")
        if headers.has_body() and not (headers.is_json() or (path in MULTIPART_PATHS and headers.is_multipart())):
            return _reply(415, "unsupported content type")
        return None

    def _token_ok(self, scope: Scope, headers: _Headers) -> bool:
        expected = getattr(scope.get("app") and scope["app"].state, "access_token", None)
        if not expected:
            return False
        candidates = [headers.first(ACCESS_HEADER), _cookie(headers.first("cookie"), ACCESS_COOKIE)]
        return any(c and hmac.compare_digest(c.encode("utf-8"), expected.encode("utf-8")) for c in candidates)

    def _cors_origin(self, scope: Scope) -> str | None:
        origin = _Headers(scope).first("origin")
        return origin if origin and origin == self.config.extension_origin else None

    # ------------------------------------------------------------------ response plumbing
    async def _send_reply(self, send: Send, status: int, headers: list, body: bytes, cors: str | None = None,
                          preflight: bool = False, pna: bool = False) -> None:
        full = [*headers, *SECURITY_HEADERS, (b"cache-control", b"no-store")]
        full.extend(_cors_headers(cors, preflight=preflight, pna=pna))
        await send({"type": "http.response.start", "status": status, "headers": full})
        await send({"type": "http.response.body", "body": body})

    async def _run(self, scope: Scope, receive: Receive, send: Send, limit: int, cors: str | None) -> None:
        # Buffer the (small) body first so an oversized one is refused with 413 before any route sees it.
        body = b""
        if _Headers(scope).has_body():
            chunks: list[bytes] = []
            size = 0
            while True:
                message = await receive()
                if message["type"] != "http.request":
                    break
                size += len(message.get("body", b""))
                if size > limit:
                    await self._send_reply(send, *_reply(413, "request body too large"), cors)
                    return
                chunks.append(message.get("body", b""))
                if not message.get("more_body", False):
                    break
            body = b"".join(chunks)
        delivered = False

        async def replay_receive() -> MutableMapping[str, Any]:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        async def guarded_send(message: MutableMapping[str, Any]) -> None:
            if message["type"] == "http.response.start":
                names = {name for name, _ in SECURITY_HEADERS}
                kept = [(k, v) for k, v in message.get("headers", [])
                        if not k.lower().startswith(b"access-control-") and k.lower() not in names]
                kept.extend(SECURITY_HEADERS)
                kept.extend(_cors_headers(cors))
                if _is_api(scope["path"]) and not any(k.lower() == b"cache-control" for k, _ in kept):
                    kept.append((b"cache-control", b"no-store"))
                message = {**message, "headers": kept}
            await send(message)

        started = False

        async def tracking_send(message: MutableMapping[str, Any]) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await guarded_send(message)

        try:
            await self.app(scope, replay_receive, tracking_send)
        except Exception as exc:
            # Answered from inside the guard so the 500 carries the security headers, and logged once through
            # the redacting logger instead of letting the server print an unredacted traceback.
            log.error("unhandled error in %s %s: %s", scope["method"], scope["path"], type(exc).__name__, exc_info=exc)
            if started:
                raise
            await self._send_reply(send, *_reply(500, "internal error"), cors)


def _is_api(path: str) -> bool:
    """Case-insensitive and slash-tolerant, so no spelling of an API path can dodge the access token."""
    return ("/" + path.lstrip("/")).lower().startswith("/api")


def _body_limit(path: str) -> int:
    if path.startswith(INGEST_PREFIX):
        return MAX_INGEST_BODY_BYTES
    return MAX_BODY_BYTES if path in MULTIPART_PATHS else MAX_JSON_BODY_BYTES


def _cors_headers(origin: str | None, preflight: bool = False, pna: bool = False) -> list[tuple[bytes, bytes]]:
    """CORS for the one allowed extension origin on ingest only. Real responses carry just the origin; the preflight adds
    the method and header lists, and Private Network Access consent only when Chrome asked for it."""
    if not origin:
        return []
    headers = [(b"access-control-allow-origin", origin.encode("ascii")), (b"vary", b"Origin")]
    if preflight:
        headers += [(b"access-control-allow-methods", b"POST"), (b"access-control-allow-headers", b"authorization, content-type"),
                    (b"access-control-max-age", b"600")]
        if pna:
            headers.append((b"access-control-allow-private-network", b"true"))
    return headers


def _check_oauth_query(raw: bytes) -> tuple[int, list, bytes] | None:
    try:
        pairs = parse_qsl(raw.decode("ascii"), keep_blank_values=True, strict_parsing=bool(raw))
    except (UnicodeDecodeError, ValueError):
        return _reply(400, "invalid query")
    seen: set[str] = set()
    for key, value in pairs:
        rule = _QUERY_RULES.get(key)
        if rule is None or key in seen or not value or len(value) > rule[1] or not rule[0].match(value):
            return _reply(400, "invalid query")
        seen.add(key)
    state = dict(pairs).get("state", "")
    if len(state) < _STATE_MIN:
        return _reply(400, "invalid query")
    return None


def _cookie(header: str | None, name: str) -> str | None:
    if not header:
        return None
    jar: SimpleCookie = SimpleCookie()
    try:
        jar.load(header)
    except CookieError:
        return None
    morsel = jar.get(name)
    return morsel.value if morsel else None


class _Headers:
    def __init__(self, scope: Scope) -> None:
        self._items = [(k.decode("latin-1").lower(), v.decode("latin-1")) for k, v in scope.get("headers", [])]

    def all(self, name: str) -> list[str]:
        return [v for k, v in self._items if k == name]

    def first(self, name: str) -> str | None:
        values = self.all(name)
        return values[0] if values else None

    def has_body(self) -> bool:
        length = self.first("content-length")
        return bool((length and length.isdigit() and int(length) > 0) or self.first("transfer-encoding"))

    def length_over(self, limit: int) -> bool:
        length = self.first("content-length")
        return bool(length and length.isdigit() and int(length) > limit)

    def _media_type(self) -> str:
        return (self.first("content-type") or "").split(";", 1)[0].strip().lower()

    def is_json(self) -> bool:
        return self._media_type() == "application/json"

    def is_multipart(self) -> bool:
        return self._media_type() == "multipart/form-data"
