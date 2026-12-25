"""Gmail read-only alerts (T1) through the USER'S OWN Google Cloud project (Desktop OAuth client).

Flow: `start_authorization` (API process, no network) -> browser -> Google -> loopback callback on
127.0.0.1 -> `receive_callback` (API, validates `state`, queues a gmail_exchange task) -> `exchange` (worker,
PKCE code exchange) -> refresh token kept only in the SecretStore. `poll` (worker) reads only the allow-listed
senders' messages with the minimum scope (gmail.readonly), incrementally by history id; mail bodies are parsed
into postings in memory and discarded. `revoke` revokes at Google and deletes everything local.

Internal `integrations` rows: `gmail` (public config + status), `gmail_state` ({history_id}),
`gmail_oauth` ({pending: {sha256(state): {expires_at, code}}}, entries live 10 minutes, single use). The PKCE verifier is
never in this row: the random verifier and the one-time authorisation code wait in the SecretStore secret
`gmail:oauth_pending` until the worker exchanges them.
"""
from __future__ import annotations

import base64
import logging
import re
from dataclasses import dataclass
from email.utils import parseaddr
from urllib.parse import urlencode

from contracts.models import NormalizedPosting
from jhp.integrations.email_alerts import AlertTemplates, parse_alert_mail
from jhp.integrations.eml import EmlRejected, parse_eml
from jhp.integrations.postings import client_id_for
from jhp.integrations.safe_http import FetchError, SafeFetcher
from jhp.integrations.gmail_oauth import (
    CALLBACK_PATH, GMAIL_SCOPE, CallbackOutcome, GmailAuthorization, GmailError,
)
from jhp.integrations.store import InboxWriter
from jhp.integrations.wiring import IntegrationServices

TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
MAX_MESSAGES_PER_POLL = 100
MAX_HISTORY_PAGES = 5
INITIAL_WINDOW = "newer_than:7d"
_ADDRESS = re.compile(r"^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,189}$")
RECONNECT_MESSAGE = "Google rejected the stored authorisation; reconnect Gmail."
REVOKE_UNCONFIRMED_MESSAGE = "Disconnected here, but Google did not confirm; also remove the app at myaccount.google.com."


class ReconnectNeeded(GmailError):
    """The refresh token is no longer valid (revoked or expired): the user must connect again."""


@dataclass
class GmailPollResult:
    queued: int = 0
    messages_read: int = 0
    skipped: int = 0  # messages that could not be fetched or parsed (too large, API error); never block the sync
    untrusted: int = 0  # allow-listed sender but spam/trash or failing DMARC: never turned into postings


log = logging.getLogger("jhp.worker")

_UNTRUSTED_LABELS = frozenset({"SPAM", "TRASH"})
GOOGLE_AUTHSERV = "mx.google.com"
_COMMENT = re.compile(r"\([^()]*\)")
_QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"')
_HEADER_FROM = re.compile(r"(?:^|\s)header\.from=([^\s;]+)", re.I)


def _strip_comments(value: str) -> str:
    """Remove RFC 5322 comments (nested ones too) and quoted strings, which can hide or fake tokens."""
    text = _QUOTED.sub("", value)
    for _ in range(20):
        stripped = _COMMENT.sub(" ", text)
        if stripped == text:
            break
        text = stripped
    return text


def _dmarc_verdict(header_value: str, from_domain: str) -> str | None:
    """"pass", "fail" or None (not Google's, unparsable, or not for this From domain) for ONE Authentication-Results value.

    Parsed, not searched: the authserv-id (first token before the first ';') must be exactly mx.google.com, comments and
    quoted strings are removed first, and only a clause that STARTS with `dmarc=` counts (so "dmarc=pass" inside a
    comment, an spf clause or a property of another method is ignored). A pass must carry header.from= equal to the
    From domain."""
    clauses = [" ".join(c.split()) for c in _strip_comments(" ".join(header_value.split())).split(";")]
    authserv = clauses[0].split(" ")[0].lower() if clauses and clauses[0] else ""
    if authserv != GOOGLE_AUTHSERV:
        return None
    verdicts = []
    for clause in clauses[1:]:
        match = re.match(r"dmarc=([a-z]+)\b(.*)$", clause, re.I)
        if not match:
            continue
        if match.group(1).lower() != "pass":
            verdicts.append("fail")
            continue
        header_from = _HEADER_FROM.search(match.group(2))
        verdicts.append("pass" if header_from and header_from.group(1).strip("<>").lower() == from_domain else "fail")
    if not verdicts:
        return None
    return "pass" if all(v == "pass" for v in verdicts) else "fail"


def _trusted_sender(meta: dict, header_list: list[dict], from_address: str) -> bool:
    """A From address on the allow-list is only a claim. Auto-ingest requires that Gmail did not file the message as
    SPAM or TRASH (history.list also reports those) AND that every Authentication-Results header written by
    mx.google.com says `dmarc=pass` for the From domain. Missing, unparsable, foreign-server or conflicting results
    mean untrusted: the message is skipped, never guessed at."""
    if _UNTRUSTED_LABELS & {str(label).upper() for label in meta.get("labelIds", []) if isinstance(label, str)}:
        return False
    domain = from_address.rpartition("@")[2].lower()
    values = [h.get("value", "") for h in header_list if str(h.get("name", "")).lower() == "authentication-results"]
    verdicts = [_dmarc_verdict(value, domain) for value in values]
    google = [v for v in verdicts if v is not None]
    return bool(domain) and bool(google) and all(v == "pass" for v in google) and verdicts[0] == "pass"


class _OfflineFetcher:
    """Used in the API process, which must never make outbound calls (start/callback need none)."""

    def get(self, *_args, **_kwargs):
        raise FetchError("network", "the API process makes no outbound calls")

    post = get


class GmailIntegration(GmailAuthorization):
    def __init__(self, services: IntegrationServices, fetcher: SafeFetcher | None = None,
                 templates: AlertTemplates | None = None) -> None:
        super().__init__(services)
        self._fetcher = fetcher or _OfflineFetcher()
        self._templates = templates
        self._inbox = InboxWriter(services.engine, services.clock)

    # ----------------------------------------------------------------- worker: exchange, poll, revoke
    def exchange(self, state_id: str) -> None:
        self.prune_expired()
        entry = self._pending().get(state_id)
        secret = self._secret_entries().get(state_id)
        if entry is None or not entry.get("code") or not secret or not secret.get("code") or not secret.get("verifier"):
            raise GmailError("The Gmail sign-in expired; start again.")
        client_id, client_secret = self._client_credentials()
        form = {"grant_type": "authorization_code", "code": secret["code"], "code_verifier": secret["verifier"],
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
        url = f"{API}{path}" + (f"?{urlencode(query, doseq=True)}" if query else "")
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
        """Read new alert mails and queue their postings in `inbox` (idempotent)."""
        postings, result = self.read_new_postings()
        result.queued = sum(1 for p in postings if self._inbox.add(p, client_id_for("gmail", p.url)))
        return result

    def read_new_postings(self) -> tuple[list[NormalizedPosting], GmailPollResult]:
        """Download and parse the allow-listed senders' new mails; returns the postings (nothing is queued here)."""
        result = GmailPollResult()
        postings: list[NormalizedPosting] = []
        config = self._config()
        allow = self._allowlist()
        if not config.get("enabled") or not allow or not self._svc.secrets.get("gmail:refresh_token"):
            return postings, result  # not connected: nothing else is touched (no pending-state housekeeping either)
        try:
            self.prune_expired()
        except GmailError:
            log.warning("gmail pending-state cleanup skipped")  # housekeeping must never stop the sync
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
            postings.extend(self._read_message(access, message_id, allow, result))
        if new_history:
            self._store.put("gmail_state", {"history_id": new_history}, status="internal")
        self._set_status("ok", ok=True)
        return postings, result

    def _read_message(self, access: str, message_id: str, allow: list[str], result: GmailPollResult) -> list[NormalizedPosting]:
        if not re.fullmatch(r"[A-Za-z0-9]{1,64}", message_id):
            return []
        try:
            meta = self._api(access, f"/messages/{message_id}", format="metadata", metadataHeaders=["From", "Authentication-Results"])
            header_list = meta.get("payload", {}).get("headers", [])
            headers = {h.get("name", "").lower(): h.get("value", "") for h in reversed(header_list)}  # first occurrence wins
            from_address = parseaddr(headers.get("from", ""))[1].lower()
            if from_address not in allow:
                return []
            if not _trusted_sender(meta, header_list, from_address):
                result.untrusted += 1
                return []
            raw = self._api(access, f"/messages/{message_id}", format="raw").get("raw", "")
            data = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
            mail = parse_eml(data)
        except ReconnectNeeded:
            raise  # a rejected authorisation is fatal for the whole poll
        except (FetchError, GmailError) as error:
            # One oversized, slow or failing message must not stall the sync forever: skip it, count it, log the class only.
            result.skipped += 1
            log.warning("gmail message skipped: %s", getattr(error, "code", type(error).__name__))
            return []
        except (LookupError, EmlRejected, ValueError):
            return []
        if mail.sender not in allow:
            return []
        result.messages_read += 1
        return parse_alert_mail(mail, origin="gmail", templates=self._templates)

    def revoke(self) -> None:
        """Revoke at Google, then forget everything local: token, half-finished sign-ins (verifier, code) and sync state.

        The local part always runs, whatever Google answers. If Google did not confirm, the user is told to remove the
        access there, because the token needed for a second attempt is gone."""
        token = self._svc.secrets.get("gmail:refresh_token")
        confirmed = not token
        try:
            confirmed = confirmed or self._revoke_at_google(token)
        finally:
            self._forget_everything_local()
            self._set_status("off", None if confirmed else REVOKE_UNCONFIRMED_MESSAGE)
        self._events.add("gmail_disconnected", "integration", "gmail", {"confirmed_by_google": confirmed})

    def _revoke_at_google(self, token: str) -> bool:
        try:
            status = self._fetcher.post(REVOKE_URL, form={"token": token}).status
        except FetchError:
            return False
        return status in (200, 400)  # 400: Google does not know the token (any more)

    def _forget_everything_local(self) -> None:
        self._svc.secrets.delete("gmail:refresh_token")
        self._store.delete("gmail_oauth")  # first the states, so a late callback finds nothing to claim
        self._store.delete("gmail_state")
        self.forget_pending_secret()


__all__ = ["CallbackOutcome", "GMAIL_SCOPE", "GmailError", "GmailIntegration", "GmailPollResult", "ReconnectNeeded"]
