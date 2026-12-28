"""Gmail OAuth authorisation step (API process): builds the Google consent URL with `state` and PKCE and
validates the loopback callback. No network access and no HTTP client import: the code exchange, sync and
revoke live in jhp.integrations.gmail and run in the worker.

Pending authorisations are split by sensitivity:
- the `gmail_oauth` integrations row holds only {sha256(state): {expires_at, code: bool}} (no secret, safe to export);
- the SecretStore secret `gmail:oauth_pending` holds the random PKCE verifier and, after the callback, the one-time
  authorisation code, keyed by the same hash, and is deleted when the last entry is used up.
The state is single use: the callback claims it with a compare-and-swap on the row.
"""
from __future__ import annotations

import base64
import hashlib
import json
import threading
import secrets as token_source
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlencode

from contracts.models import TaskKind
from jhp.core.redaction import register_secret
from jhp.integrations.store import EventLog, IntegrationsStore, TaskQueue, iso, parse_iso
from jhp.integrations.wiring import IntegrationServices

GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
CALLBACK_PATH = "/api/oauth/gmail/callback"
STATE_TTL = timedelta(minutes=10)
MAX_PENDING = 5
PENDING_SECRET = "gmail:oauth_pending"
_SECRET_LOCK = threading.Lock()  # serialises read-modify-write of the pending secret inside one process


class GmailError(Exception):
    """A Gmail step failed; the message is safe to show (never contains tokens or response bodies)."""


@dataclass(frozen=True)
class CallbackOutcome:
    result: str  # "ok" | "denied" | "invalid"
    task_id: int | None = None
    state_id: str | None = None


def _state_id(state: str) -> str:
    return hashlib.sha256(state.encode("utf-8")).hexdigest()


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

    # The pending secret: {state_hash: {"verifier": str, "code": str | None}}
    def _secret_entries(self) -> dict[str, dict]:
        try:
            raw = self._svc.secrets.get(PENDING_SECRET)
        except ValueError as error:
            raise self._unsupported() from error
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            data = {}
        entries = data if isinstance(data, dict) else {}
        self._mask_in_logs(entries)
        return entries

    @staticmethod
    def _mask_in_logs(entries: dict[str, dict]) -> None:
        """The SecretStore registers the stored JSON as one value; each verifier and code must be masked on its own too."""
        for entry in entries.values():
            for value in entry.values() if isinstance(entry, dict) else ():
                if isinstance(value, str):
                    register_secret(value)

    @staticmethod
    def _unsupported() -> GmailError:
        return GmailError("Gmail sign-in needs a newer version of the app: its secret storage does not know "
                          f"{PENDING_SECRET!r} yet. Nothing was changed.")

    def _write_secret_entries(self, entries: dict[str, dict]) -> None:
        try:
            if entries:
                self._svc.secrets.put(PENDING_SECRET, json.dumps(entries))
            else:
                self._svc.secrets.delete(PENDING_SECRET)
        except ValueError as error:
            raise self._unsupported() from error

    def _change_secret_entries(self, change) -> None:
        with _SECRET_LOCK:
            entries = self._secret_entries()
            change(entries)
            self._mask_in_logs(entries)
            self._write_secret_entries(entries)

    def forget_pending_secret(self) -> None:
        """Delete every waiting verifier and code. A store that does not know the name cannot hold any."""
        with _SECRET_LOCK:
            try:
                self._write_secret_entries({})
            except GmailError:
                return

    def prune_expired(self) -> None:
        """Forget expired authorisations (row and secret) without waiting for a new start."""
        now = self._svc.clock.now()
        kept: dict[str, dict] = {}

        def prune(raw: dict) -> dict:
            pending = {k: v for k, v in raw.get("pending", {}).items() if parse_iso(v["expires_at"]) > now}
            kept.clear()
            kept.update(pending)
            return {"pending": pending}

        if self._store.get("gmail_oauth") is not None:
            self._store.update_atomic("gmail_oauth", prune)
            self._change_secret_entries(lambda entries: [entries.pop(k) for k in list(entries) if k not in kept])

    def _client_credentials(self) -> tuple[str, str]:
        client_id, client_secret = self._svc.secrets.get("gmail:client_id"), self._svc.secrets.get("gmail:client_secret")
        if not client_id or not client_secret:
            raise GmailError("Add your Google OAuth client id and client secret first (Settings, Gmail).")
        return client_id, client_secret

    # ----------------------------------------------------------------- authorization (API process, no network)
    def start_authorization(self) -> str:
        client_id, _ = self._client_credentials()
        now = self._svc.clock.now()
        self.prune_expired()
        config = self._config()
        send = bool(config.get("enabled") and config.get("send_followups"))
        state = token_source.token_urlsafe(32)
        state_id = _state_id(state)
        verifier = token_source.token_urlsafe(32)  # 43 characters, random: independent of the state and of any secret
        self._change_secret_entries(lambda entries: entries.__setitem__(state_id, {"verifier": verifier, "code": None}))
        kept: dict[str, dict] = {}

        def add(raw: dict) -> dict:
            pending = {k: v for k, v in raw.get("pending", {}).items() if parse_iso(v["expires_at"]) > now}
            while len(pending) >= MAX_PENDING:
                pending.pop(min(pending, key=lambda k: pending[k]["expires_at"]))
            pending[state_id] = {"expires_at": iso(now + STATE_TTL), "code": False, **({"send_followups": True} if send else {})}
            kept.clear()
            kept.update(pending)
            return {"pending": pending}

        self._store.update_atomic("gmail_oauth", add)
        self._change_secret_entries(lambda entries: [entries.pop(k) for k in list(entries) if k not in kept])
        query = urlencode({
            "client_id": client_id, "redirect_uri": self._svc.public_origin + CALLBACK_PATH, "response_type": "code",
            "scope": f"{GMAIL_SCOPE} {GMAIL_SEND_SCOPE}" if send else GMAIL_SCOPE, "state": state, "code_challenge": _challenge(verifier), "code_challenge_method": "S256",
            "access_type": "offline", "prompt": "consent", "include_granted_scopes": "false",
        })
        return f"{AUTH_URL}?{query}"

    def receive_callback(self, state: str, code: str | None, error: str | None) -> CallbackOutcome:
        state_id = _state_id(state)
        now = self._svc.clock.now()
        if state_id not in self._pending():
            return CallbackOutcome("invalid")  # unknown state (this route needs no token): write nothing at all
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
                return raw  # already claimed by an earlier callback (the code itself is in the SecretStore)
            if error or not code:
                pending.pop(state_id)
                verdict["result"] = "denied" if error else "invalid"
                return {"pending": pending}
            pending[state_id] = {**entry, "code": True}
            verdict["result"] = "ok"
            return {"pending": pending}

        self._store.update_atomic("gmail_oauth", claim)
        if verdict["result"] != "ok":
            try:
                self.prune_expired()
                self._change_secret_entries(lambda entries: entries.pop(state_id, None) if state_id not in self._pending() else None)
            except GmailError:
                pass  # the entry's secret could not be cleaned up; the state itself is already spent
            return CallbackOutcome(verdict["result"])
        try:
            self._change_secret_entries(lambda entries: entries.get(state_id, {}).__setitem__("code", code))
        except GmailError:
            self._drop_pending(state_id)
            return CallbackOutcome("invalid")
        task_id = self._tasks.enqueue(TaskKind.GMAIL_EXCHANGE.value, {"state_id": state_id})
        return CallbackOutcome("ok", task_id=task_id, state_id=state_id)

    def _drop_pending(self, state_id: str) -> None:
        def drop(raw: dict) -> dict:
            pending = dict(raw.get("pending", {}))
            pending.pop(state_id, None)
            return {"pending": pending}

        self._store.update_atomic("gmail_oauth", drop)
        self._change_secret_entries(lambda entries: entries.pop(state_id, None))
