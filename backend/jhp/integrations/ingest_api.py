"""The ingest gateway behind POST /api/ingest/v1/postings and /events (contract A6).

Check order (each step can only reject; nothing is stored until the last one):
  1. Host allow-list (DNS-rebinding defence in depth; WP1's guard does the same for every route)
  2. Origin: absent, or exactly chrome-extension://$JHP_EXTENSION_ID, else 403 whatever the token says
  3. Bearer token: constant-time hash lookup, not revoked, not expired, client known, else 401 (never says why)
  4. Client binding: extension tokens need that Origin, contrib tokens must send none, else 403
  5. Rate limit per token (30/min, postings also 2 s apart) -> 429 {retry_after}
  6. Content-Type application/json -> 415; body read with a hard 512 KB cap -> 413
  7. Strict schema (models.IngestPosting / IngestEvent: no HTML, no unknown fields) -> 422 {errors[]}
  8. Tier switch for the capture method, page host matches `source`, contrib source not paused by walls -> 403/422
  9. INSERT into `inbox` (client_id = body id, idempotent) -> 201 queued | duplicate
Error bodies never echo request content.
"""
from __future__ import annotations

import re
import threading
from collections import defaultdict, deque
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from pydantic import ValidationError

from contracts.env import ALLOWED_HOSTS
from contracts.models import (
    INGEST_MIN_SPACING_S, INGEST_RATE_PER_MINUTE, MAX_INGEST_BODY_BYTES, IngestEvent, IngestPosting, NormalizedPosting,
)
from jhp.integrations.postings import clean_field
from jhp.integrations.store import InboxWriter
from jhp.integrations.urls import clean_https_url
from jhp.integrations.textutil import clean_text
from jhp.integrations.tokens import AuthenticatedToken, IngestTokenStore
from jhp.integrations.walls import WallLog
from jhp.integrations.wiring import IntegrationServices

EXTENSION_ORIGIN_PREFIX = "chrome-extension://"
_BEARER = re.compile(r"^Bearer (\S{1,200})$")
_SAFE_LOC = re.compile(r"^[a-z_]{1,40}$")
WINDOW_S = 60
ANON_FAILURES_PER_MINUTE = 120

# capture.method -> (token client allowed to send it, tier switch that must be on)
METHOD_RULES = {
    "extension_click": ("extension", "t2"),
    "guest_cli": ("contrib", "t3"),
    "helper_search": ("contrib", "t4"),
}
# `source` -> page host suffixes that may carry it; "other" accepts any public https page.
SOURCE_HOSTS = {
    "linkedin": ("linkedin.com",),
    "indeed": ("indeed.com",),
    "wellfound": ("wellfound.com",),
    "hiringcafe": ("hiring.cafe", "hiringcafe.com"),
}


@dataclass(frozen=True)
class GatewayResponse:
    status: int
    body: dict | None = None
    headers: dict[str, str] = field(default_factory=dict)


def _error(status: int, *messages: str, **headers: str) -> GatewayResponse:
    return GatewayResponse(status, {"errors": list(messages)}, headers)


class SlidingLimiter:
    """Per-key sliding window plus minimum spacing, in the injected clock's seconds. Thread-safe."""

    def __init__(self, limit: int, window_s: int = WINDOW_S) -> None:
        self._limit, self._window = limit, window_s
        self._hits: dict[object, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key: object, now: float) -> deque[float]:
        hits = self._hits[key]
        while hits and hits[0] <= now - self._window:
            hits.popleft()
        if not hits:
            self._hits.pop(key, None)
            return self._hits[key]
        return hits

    def acquire(self, key: object, now: float, spacing_s: float = 0) -> int:
        """0 when the hit is allowed (and recorded); else the seconds to wait."""
        with self._lock:
            hits = self._prune(key, now)
            if spacing_s and hits and now - hits[-1] < spacing_s:
                return max(1, int(spacing_s - (now - hits[-1]) + 0.999))
            if len(hits) >= self._limit:
                return max(1, int(hits[0] + self._window - now + 0.999))
            hits.append(now)
            return 0

    def record(self, key: object, now: float) -> int:
        """Count an event (a failed login); returns seconds to wait when over the limit, else 0."""
        return self.acquire(key, now)


def _validation_errors(error: ValidationError) -> list[str]:
    messages = []
    for item in error.errors()[:20]:
        loc = ".".join(str(p) if isinstance(p, int) or _SAFE_LOC.match(str(p)) else "?" for p in item["loc"])
        messages.append(f"{loc or 'body'}: {item['type']}"[:120])
    return messages or ["invalid body"]


class IngestGateway:
    def __init__(self, services: IntegrationServices) -> None:
        self._svc = services
        self._tokens = IngestTokenStore(services.engine, services.clock)
        self._inbox = InboxWriter(services.engine, services.clock)
        self._walls = WallLog(services.engine, services.clock)
        self._limiter = SlidingLimiter(INGEST_RATE_PER_MINUTE)
        self._anon = SlidingLimiter(ANON_FAILURES_PER_MINUTE)

    # ----------------------------------------------------------------- shared prechecks
    @property
    def extension_origin(self) -> str | None:
        return f"{EXTENSION_ORIGIN_PREFIX}{self._svc.extension_id}" if self._svc.extension_id else None

    def cors_headers(self, origin: str | None) -> dict[str, str]:
        if origin and origin == self.extension_origin:
            return {"Access-Control-Allow-Origin": origin, "Vary": "Origin"}
        return {}

    def preflight(self, origin: str | None, host: str | None) -> GatewayResponse:
        if host not in ALLOWED_HOSTS or not origin or origin != self.extension_origin:
            return _error(403, "forbidden")
        return GatewayResponse(204, None, {
            **self.cors_headers(origin), "Access-Control-Allow-Methods": "POST, OPTIONS",
            "Access-Control-Allow-Headers": "authorization, content-type", "Access-Control-Max-Age": "600"})

    def precheck(self, host: str | None, origin: str | None, authorization: str | None,
                 posting: bool) -> GatewayResponse | AuthenticatedToken:
        """Steps 1-5. Returns the authenticated token, or the rejection to send."""
        now = self._svc.clock.now().timestamp()
        if host not in ALLOWED_HOSTS:
            return _error(403, "forbidden")
        if origin is not None and origin != self.extension_origin:
            return _error(403, "forbidden")
        match = _BEARER.match(authorization or "")
        token = self._tokens.authenticate(match.group(1)) if match else None
        if token is None:
            wait = self._anon.record("anon", now)
            if wait:
                return GatewayResponse(429, {"retry_after": wait}, {"Retry-After": str(wait)})
            return _error(401, "unauthorized")
        if (token.client == "extension") != (origin is not None):
            return _error(403, "forbidden")
        wait = self._limiter.acquire(token.id, now, INGEST_MIN_SPACING_S if posting else 0)
        if wait:
            return GatewayResponse(429, {"retry_after": wait}, {"Retry-After": str(wait)})
        return token

    # ----------------------------------------------------------------- handlers
    def handle_posting(self, token: AuthenticatedToken, body: bytes) -> GatewayResponse:
        if len(body) > MAX_INGEST_BODY_BYTES:
            return _error(413, "body too large")
        try:
            posting = IngestPosting.model_validate_json(body)
        except ValidationError as error:
            return _error(422, *_validation_errors(error))
        urls = self._clean_urls(posting)
        if isinstance(urls, GatewayResponse):
            return urls
        posting = posting.model_copy(update={
            "capture": posting.capture.model_copy(update={"page_url": urls["page_url"]}),
            "apply_url": urls["apply_url"], "company_url": urls["company_url"],
        })
        rule = METHOD_RULES.get(posting.capture.method)
        if rule is None or rule[0] != token.client:
            return _error(403, "this token may not send that capture method")
        if not getattr(self._svc.settings.get().sources_tiers, rule[1]):
            return _error(403, "this source tier is switched off in settings")
        host = (urlsplit(posting.capture.page_url).hostname or "").lower()
        suffixes = SOURCE_HOSTS.get(posting.source)
        if suffixes and not any(host == s or host.endswith("." + s) for s in suffixes):
            return _error(422, "page_url does not belong to source")
        if token.client == "contrib" and posting.source in SOURCE_HOSTS and self._walls.is_paused(posting.source):
            return _error(403, "source paused after repeated walls; re-enable it in settings")
        title, company = clean_field(posting.title, 300), clean_field(posting.company, 200)
        if not title or not company:
            return _error(422, "title and company must contain text")
        cleaned = posting.model_copy(update={
            "title": title, "company": company, "description_text": clean_text(posting.description_text),
            "location": clean_field(posting.location, 200) or None if posting.location else None,
            "salary_text": clean_field(posting.salary_text, 200) or None if posting.salary_text else None,
            "source_job_id": clean_field(posting.source_job_id, 200) or None if posting.source_job_id else None,
        })
        normalized = NormalizedPosting.from_ingest(cleaned)
        queued = self._inbox.add(normalized, str(posting.id))
        return GatewayResponse(201, {"status": "queued" if queued else "duplicate", "job_id": None})

    @staticmethod
    def _clean_urls(posting: IngestPosting) -> dict[str, str | None] | GatewayResponse:
        """The same URL hygiene every other source gets: public https names only (no IP literals, ports, localhost
        or single-label intranet hosts), no fragment. The contract's HttpsUrl regex alone accepts all of those."""
        cleaned: dict[str, str | None] = {}
        for name, value in (("page_url", posting.capture.page_url), ("apply_url", posting.apply_url), ("company_url", posting.company_url)):
            if value is None:
                cleaned[name] = None
                continue
            url = clean_https_url(value)
            if url is None:
                return _error(422, f"{name} must be a public https URL")
            cleaned[name] = url
        return cleaned

    def handle_event(self, token: AuthenticatedToken, body: bytes) -> GatewayResponse:
        if len(body) > MAX_INGEST_BODY_BYTES:
            return _error(413, "body too large")
        try:
            event = IngestEvent.model_validate_json(body)
        except ValidationError as error:
            return _error(422, *_validation_errors(error))
        if clean_https_url(event.url) is None:
            return _error(422, "url must be a public https URL")
        tiers = self._svc.settings.get().sources_tiers
        if not (tiers.t2 if token.client == "extension" else tiers.t3 or tiers.t4):
            return _error(403, "this source tier is switched off in settings")  # walls are only taken from tiers that are on
        self._walls.record(event, token.client)
        return GatewayResponse(202)
