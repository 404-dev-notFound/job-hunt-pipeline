"""Gmail read-only alerts (T1) through the USER'S OWN Google Cloud project (Desktop OAuth client).

Flow: `start_authorization` (API process, no network) -> browser -> Google -> loopback callback on
127.0.0.1 -> `receive_callback` (API, validates `state`, queues a gmail_exchange task) -> `exchange` (worker,
PKCE code exchange) -> refresh token kept only in the SecretStore. `poll` (worker) reads only the allow-listed
senders' messages with the minimum scope (gmail.readonly), incrementally by history id; mail bodies are parsed
into postings in memory and discarded. `revoke` revokes at Google and deletes everything local.

Internal `integrations` rows: `gmail` (public config + status), `gmail_state` ({history_id}),
`gmail_oauth` ({pending: {sha256(state): {verifier, expires_at, code}}}, entries live 10 minutes, single use).
"""
from __future__ import annotations

import base64
import hashlib
import re
import secrets as token_source
from dataclasses import dataclass
from datetime import timedelta
from email.utils import parseaddr
from urllib.parse import urlencode

from contracts.models import TaskKind
from jhp.integrations.email_alerts import AlertTemplates, parse_alert_mail
from jhp.integrations.eml import EmlRejected, parse_eml
from jhp.integrations.postings import client_id_for
from jhp.integrations.safe_http import FetchError, SafeFetcher
from jhp.integrations.store import EventLog, InboxWriter, IntegrationsStore, TaskQueue, iso, parse_iso
from jhp.integrations.wiring import IntegrationServices

GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
CALLBACK_PATH = "/api/oauth/gmail/callback"
STATE_TTL = timedelta(minutes=10)
MAX_PENDING = 5
MAX_MESSAGES_PER_POLL = 100
MAX_HISTORY_PAGES = 5
INITIAL_WINDOW = "newer_than:7d"
_ADDRESS = re.compile(r"^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,189}$")
RECONNECT_MESSAGE = "Google rejected the stored authorisation; reconnect Gmail."


class GmailError(Exception):
    """A Gmail step failed; the message is safe to show (never contains tokens or response bodies)."""


class ReconnectNeeded(GmailError):
    """The refresh token is no longer valid (revoked or expired): the user must connect again."""


@dataclass(frozen=True)
class CallbackOutcome:
    result: str  # "ok" | "denied" | "invalid"
    task_id: int | None = None
    state_id: str | None = None


@dataclass
class GmailPollResult:
    queued: int = 0
    messages_read: int = 0


def _state_id(state: str) -> str:
    return hashlib.sha256(state.encode("utf-8")).hexdigest()


def _challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode().rstrip("=")


class _OfflineFetcher:
    """Used in the API process, which must never make outbound calls (start/callback need none)."""

    def get(self, *_args, **_kwargs):
        raise FetchError("network", "the API process makes no outbound calls")

    post = get


class GmailIntegration:
    def __init__(self, services: IntegrationServices, fetcher: SafeFetcher | None = None,
                 templates: AlertTemplates | None = None) -> None:
        self._svc = services
        self._fetcher = fetcher or _OfflineFetcher()
        self._templates = templates
        self._store = IntegrationsStore(services.engine, services.clock)
        self._inbox = InboxWriter(services.engine, services.clock)
        self._tasks = TaskQueue(services.engine, services.clock)
        self._events = EventLog(services.engine, services.clock)

    # ----------------------------------------------------------------- configuration helpers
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
        client_id, _ = self._client_credentials()
        now = self._svc.clock.now()
        pending = {k: v for k, v in self._pending().items() if parse_iso(v["expires_at"]) > now}
        while len(pending) >= MAX_PENDING:
            pending.pop(min(pending, key=lambda k: pending[k]["expires_at"]))
        state = token_source.token_urlsafe(32)
        verifier = token_source.token_urlsafe(64)
        pending[_state_id(state)] = {"verifier": verifier, "expires_at": iso(now + STATE_TTL), "code": None}
        self._save_pending(pending)
        query = urlencode({
            "client_id": client_id, "redirect_uri": self._svc.public_origin + CALLBACK_PATH, "response_type": "code",
            "scope": GMAIL_SCOPE, "state": state, "code_challenge": _challenge(verifier), "code_challenge_method": "S256",
            "access_type": "offline", "prompt": "consent", "include_granted_scopes": "false",
        })
        return f"{AUTH_URL}?{query}"

    def receive_callback(self, state: str, code: str | None, error: str | None) -> CallbackOutcome:
        state_id = _state_id(state)
        pending = self._pending()
        entry = pending.get(state_id)
        if entry is None or parse_iso(entry["expires_at"]) <= self._svc.clock.now() or entry.get("code"):
            if entry is not None and not entry.get("code"):
                pending.pop(state_id, None)
                self._save_pending(pending)
            return CallbackOutcome("invalid")
        if error or not code:
            pending.pop(state_id, None)
            self._save_pending(pending)
            return CallbackOutcome("denied" if error else "invalid")
        pending[state_id] = {**entry, "code": code}
        self._save_pending(pending)
        task_id = self._tasks.enqueue(TaskKind.GMAIL_EXCHANGE.value, {"state_id": state_id})
        return CallbackOutcome("ok", task_id=task_id, state_id=state_id)

    # ----------------------------------------------------------------- worker: exchange, poll, revoke
    def _drop_pending(self, state_id: str) -> None:
        pending = self._pending()
        pending.pop(state_id, None)
        self._save_pending(pending)

    def exchange(self, state_id: str) -> None:
        entry = self._pending().get(state_id)
        if entry is None or not entry.get("code"):
            raise GmailError("The Gmail sign-in expired; start again.")
        client_id, client_secret = self._client_credentials()
        form = {"grant_type": "authorization_code", "code": entry["code"], "code_verifier": entry["verifier"],
                "client_id": client_id, "client_secret": client_secret,
                "redirect_uri": self._svc.public_origin + CALLBACK_PATH}
        try:
            response = self._fetcher.post(TOKEN_URL, form=form)
        except FetchError as error:
            self._drop_pending(state_id)
            self._set_status("error", f"could not reach Google ({error.code})")
            raise GmailError("Could not reach Google to finish sign-in.") from error
        self._drop_pending(state_id)  # single use, whatever the outcome
        data = self._json(response.body)
        if response.status != 200 or not isinstance(data, dict):
            self._set_status("error", "Google refused the sign-in")
            raise GmailError("Google refused the sign-in (" + str(data.get("error", response.status))[:40] + ").")
        refresh_token = data.get("refresh_token")
        granted = set(str(data.get("scope", "")).split())
        if granted != {GMAIL_SCOPE}:
            self._revoke_quietly(refresh_token or data.get("access_token"))
            self._set_status("error", "Google granted a different scope than gmail.readonly")
            raise GmailError("Google granted a different scope than read-only Gmail; nothing was stored.")
        if not refresh_token:
            self._set_status("error", "Google returned no refresh token")
            raise GmailError("Google returned no refresh token; remove the app at myaccount.google.com and retry.")
        self._svc.secrets.put("gmail:refresh_token", refresh_token)
        self._svc.secrets.set_status("gmail:refresh_token", "ok", self._svc.clock.now())
        self._set_status("ok", ok=True)
        self._events.add("gmail_connected", "integration", "gmail", None)

    @staticmethod
    def _json(body: bytes):
        import json

        try:
            return json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeError):
            return {}

    def _revoke_quietly(self, token: str | None) -> None:
        if not token:
            return
        try:
            self._fetcher.post(REVOKE_URL, form={"token": token})
        except FetchError:
            pass

    def _access_token(self) -> str:
        refresh = self._svc.secrets.get("gmail:refresh_token")
        if not refresh:
            raise ReconnectNeeded("Gmail is not connected.")
        client_id, client_secret = self._client_credentials()
        try:
            response = self._fetcher.post(TOKEN_URL, form={
                "grant_type": "refresh_token", "refresh_token": refresh, "client_id": client_id, "client_secret": client_secret})
        except FetchError as error:
            self._set_status("error", f"could not reach Google ({error.code})")
            raise GmailError("Could not reach Google.") from error
        data = self._json(response.body)
        if response.status == 400 and isinstance(data, dict) and data.get("error") == "invalid_grant":
            self._svc.secrets.set_status("gmail:refresh_token", "invalid_key", self._svc.clock.now(), "invalid_grant")
            self._set_status("needs_reconnect", RECONNECT_MESSAGE)
            raise ReconnectNeeded(RECONNECT_MESSAGE)
        if response.status != 200 or not isinstance(data, dict) or not data.get("access_token"):
            self._set_status("error", f"token refresh failed ({response.status})")
            raise GmailError("Google did not issue an access token.")
        return str(data["access_token"])

    def _api(self, access: str, path: str, **query: str) -> dict:
        url = f"{API}{path}" + (f"?{urlencode(query)}" if query else "")
        response = self._fetcher.get(url, headers={"Authorization": f"Bearer {access}"})
        if response.status == 401:
            self._set_status("needs_reconnect", RECONNECT_MESSAGE)
            raise ReconnectNeeded(RECONNECT_MESSAGE)
        if response.status == 404:
            raise LookupError(path)
        if response.status != 200:
            raise GmailError(f"Gmail API answered {response.status}")
        data = self._json(response.body)
        return data if isinstance(data, dict) else {}

    def _allowlist(self) -> list[str]:
        return [a.lower() for a in self._config().get("sender_allowlist", []) if _ADDRESS.match(a)]

    def _message_ids_initial(self, access: str, allow: list[str]) -> list[str]:
        query = f"from:({' OR '.join(allow)}) {INITIAL_WINDOW}"
        listing = self._api(access, "/messages", q=query, maxResults="50")
        return [m["id"] for m in listing.get("messages", []) if isinstance(m, dict) and "id" in m]

    def _message_ids_since(self, access: str, history_id: str) -> tuple[list[str], str | None]:
        ids: list[str] = []
        latest: str | None = None
        token = ""
        for _ in range(MAX_HISTORY_PAGES):
            query = {"startHistoryId": history_id, "historyTypes": "messageAdded", "maxResults": "100"}
            if token:
                query["pageToken"] = token
            page = self._api(access, "/history", **query)
            for record in page.get("history", []):
                ids.extend(a["message"]["id"] for a in record.get("messagesAdded", []) if "message" in a)
            latest = str(page["historyId"]) if page.get("historyId") else latest
            token = page.get("nextPageToken", "")
            if not token:
                break
        return ids, latest

    def poll(self) -> GmailPollResult:
        result = GmailPollResult()
        config = self._config()
        allow = self._allowlist()
        if not config.get("enabled") or not allow or not self._svc.secrets.get("gmail:refresh_token"):
            return result
        access = self._access_token()
        state_row = self._store.get("gmail_state")
        history_id = state_row.config.get("history_id") if state_row else None
        new_history = None
        ids: list[str] = []
        if history_id:
            try:
                ids, new_history = self._message_ids_since(access, str(history_id))
            except LookupError:
                history_id = None  # Gmail dropped that history: fall back to a bounded full sync
        if not history_id:
            new_history = str(self._api(access, "/profile").get("historyId", ""))
            ids = self._message_ids_initial(access, allow)
        for message_id in list(dict.fromkeys(ids))[:MAX_MESSAGES_PER_POLL]:
            result.queued += self._read_message(access, message_id, allow, result)
        if new_history:
            self._store.put("gmail_state", {"history_id": new_history}, status="internal")
        self._set_status("ok", ok=True)
        return result

    def _read_message(self, access: str, message_id: str, allow: list[str], result: GmailPollResult) -> int:
        if not re.fullmatch(r"[A-Za-z0-9]{1,64}", message_id):
            return 0
        try:
            meta = self._api(access, f"/messages/{message_id}", format="metadata", metadataHeaders="From")
            headers = {h.get("name", "").lower(): h.get("value", "") for h in meta.get("payload", {}).get("headers", [])}
            if parseaddr(headers.get("from", ""))[1].lower() not in allow:
                return 0
            raw = self._api(access, f"/messages/{message_id}", format="raw").get("raw", "")
            data = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
            mail = parse_eml(data)
        except (LookupError, EmlRejected, ValueError):
            return 0
        if mail.sender not in allow:
            return 0
        result.messages_read += 1
        postings = parse_alert_mail(mail, origin="gmail", templates=self._templates)
        return sum(1 for p in postings if self._inbox.add(p, client_id_for("gmail", p.url)))

    def revoke(self) -> None:
        token = self._svc.secrets.get("gmail:refresh_token")
        self._revoke_quietly(token)
        self._svc.secrets.delete("gmail:refresh_token")
        self._store.delete("gmail_state")
        self._store.delete("gmail_oauth")
        self._set_status("off")
        self._events.add("gmail_disconnected", "integration", "gmail", None)
