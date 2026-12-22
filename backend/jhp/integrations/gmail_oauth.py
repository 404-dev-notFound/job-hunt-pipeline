"""Gmail OAuth authorisation step (API process): builds the Google consent URL with `state` and PKCE and
validates the loopback callback. No network access and no HTTP client import: the code exchange, sync and
revoke live in jhp.integrations.gmail and run in the worker.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets as token_source
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlencode

from contracts.models import TaskKind
from jhp.integrations.store import EventLog, IntegrationsStore, TaskQueue, iso, parse_iso
from jhp.integrations.wiring import IntegrationServices

GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
CALLBACK_PATH = "/api/oauth/gmail/callback"
STATE_TTL = timedelta(minutes=10)
MAX_PENDING = 5


class GmailError(Exception):
    """A Gmail step failed; the message is safe to show (never contains tokens or response bodies)."""


@dataclass(frozen=True)
class CallbackOutcome:
    result: str  # "ok" | "denied" | "invalid"
    task_id: int | None = None
    state_id: str | None = None


def _state_id(state: str) -> str:
    return hashlib.sha256(state.encode("utf-8")).hexdigest()


def pkce_verifier(client_secret: str, state_id: str) -> str:
    """PKCE code_verifier for one authorisation: HMAC-SHA256 keyed by the OAuth client secret over the state hash.

    Nothing secret is stored in `integrations` (which the export lists by an allowlist): the verifier is
    re-derived in the worker from the client secret held by the SecretStore. 43 base64url characters (RFC 7636).
    """
    digest = hmac.new(client_secret.encode("utf-8"), b"jhp-gmail-pkce|" + state_id.encode("ascii"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def _challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode().rstrip("=")


class GmailAuthorization:
    def __init__(self, services: IntegrationServices) -> None:
        self._svc = services
        self._store = IntegrationsStore(services.engine, services.clock)
        self._tasks = TaskQueue(services.engine, services.clock)
        self._events = EventLog(services.engine, services.clock)

    def _config(self) -> dict:
        row = self._store.get("gmail")
        return row.config if row else {"name": "gmail", "enabled": False, "sender_allowlist": []}

    def _set_status(self, status: str, error: str | None = None, ok: bool = False) -> None:
        self._store.put("gmail", self._config(), status=status, ok=ok, error=error)

    def _pending(self) -> dict[str, dict]:
        row = self._store.get("gmail_oauth")
        return dict(row.config.get("pending", {})) if row else {}

    def _save_pending(self, pending: dict[str, dict]) -> None:
        self._store.put("gmail_oauth", {"pending": pending}, status="internal")

    def _client_credentials(self) -> tuple[str, str]:
        client_id, client_secret = self._svc.secrets.get("gmail:client_id"), self._svc.secrets.get("gmail:client_secret")
        if not client_id or not client_secret:
            raise GmailError("Add your Google OAuth client id and client secret first (Settings, Gmail).")
        return client_id, client_secret

    # ----------------------------------------------------------------- authorization (API process, no network)
    def start_authorization(self) -> str:
        client_id, client_secret = self._client_credentials()
        now = self._svc.clock.now()
        state = token_source.token_urlsafe(32)
        state_id = _state_id(state)

        def add(raw: dict) -> dict:
            pending = {k: v for k, v in raw.get("pending", {}).items() if parse_iso(v["expires_at"]) > now}
            while len(pending) >= MAX_PENDING:
                pending.pop(min(pending, key=lambda k: pending[k]["expires_at"]))
            pending[state_id] = {"expires_at": iso(now + STATE_TTL), "code": None}
            return {"pending": pending}

        self._store.update_atomic("gmail_oauth", add)
        query = urlencode({
            "client_id": client_id, "redirect_uri": self._svc.public_origin + CALLBACK_PATH, "response_type": "code",
            "scope": GMAIL_SCOPE, "state": state, "code_challenge": _challenge(pkce_verifier(client_secret, state_id)), "code_challenge_method": "S256",
            "access_type": "offline", "prompt": "consent", "include_granted_scopes": "false",
        })
        return f"{AUTH_URL}?{query}"

    def receive_callback(self, state: str, code: str | None, error: str | None) -> CallbackOutcome:
        state_id = _state_id(state)
        now = self._svc.clock.now()
        verdict = {"result": "invalid"}

        def claim(raw: dict) -> dict:
            """Single use: the first callback to claim the state wins, a concurrent replay sees it already claimed."""
            pending = dict(raw.get("pending", {}))
            entry = pending.get(state_id)
            verdict["result"] = "invalid"
            if entry is None:
                return raw
            if parse_iso(entry["expires_at"]) <= now:
                pending.pop(state_id)
                return {"pending": pending}
            if entry.get("code"):
                return raw  # already claimed by an earlier callback
            if error or not code:
                pending.pop(state_id)
                verdict["result"] = "denied" if error else "invalid"
                return {"pending": pending}
            pending[state_id] = {**entry, "code": code}
            verdict["result"] = "ok"
            return {"pending": pending}

        self._store.update_atomic("gmail_oauth", claim)
        if verdict["result"] != "ok":
            return CallbackOutcome(verdict["result"])
        task_id = self._tasks.enqueue(TaskKind.GMAIL_EXCHANGE.value, {"state_id": state_id})
        return CallbackOutcome("ok", task_id=task_id, state_id=state_id)

    def _drop_pending(self, state_id: str) -> None:
        def drop(raw: dict) -> dict:
            pending = dict(raw.get("pending", {}))
            pending.pop(state_id, None)
            return {"pending": pending}

        self._store.update_atomic("gmail_oauth", drop)

