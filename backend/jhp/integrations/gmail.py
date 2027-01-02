"""Gmail read-only alerts (T1) through the USER'S OWN Google Cloud project (Desktop OAuth client).

Flow: `start_authorization` (API process, no network) -> browser -> Google -> loopback callback on
127.0.0.1 -> `receive_callback` (API, validates `state`, queues a gmail_exchange task) -> `exchange` (worker,
PKCE code exchange) -> refresh token kept only in the SecretStore. `poll` (worker) reads only the allow-listed
senders' messages with the minimum scope (gmail.readonly), incrementally by history id; mail bodies are parsed
into postings in memory and discarded. `revoke` revokes at Google and deletes everything local.

A temporary failure (rate limit, 5xx, network) never drops mail: see `jhp.integrations.gmail_cursor`.

Internal `integrations` rows: `gmail` (public config + status), `gmail_state` (sync cursor),
`gmail_oauth` ({pending: {sha256(state): {expires_at, code}}}, entries live 10 minutes, single use). The PKCE verifier is
never in this row: the random verifier and the one-time authorisation code wait in the SecretStore secret
`gmail:oauth_pending` until the worker exchanges them.
"""
from __future__ import annotations

import base64
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from email.utils import parseaddr
from urllib.parse import urlencode

from contracts.models import NormalizedPosting
from jhp.integrations.email_alerts import AlertTemplates, parse_alert_mail, supports_sender
from jhp.integrations.eml import EmlRejected, parse_eml
from jhp.integrations.gmail_cursor import RetryEntry, SyncCursor
from jhp.integrations.postings import client_id_for
from jhp.integrations.safe_http import FetchError, SafeFetcher
from jhp.integrations.gmail_oauth import (
    CALLBACK_PATH, GMAIL_SCOPE, GMAIL_SEND_SCOPE, CallbackOutcome, GmailAuthorization, GmailError,
)
from jhp.integrations.store import InboxWriter
from jhp.integrations.wiring import IntegrationServices

TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
MAX_MESSAGES_PER_POLL = 100
MAX_LIST_PAGES = 5  # listing calls per poll and kind; a longer list is continued by the next poll
LIST_PAGE_SIZE = 100
INITIAL_WINDOW = "newer_than:7d"
_ADDRESS = re.compile(r"^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,189}$")
RECONNECT_MESSAGE = "Google rejected the stored authorisation; reconnect Gmail."
REVOKE_UNCONFIRMED_MESSAGE = "Disconnected here, but Google did not confirm; also remove the app at myaccount.google.com."


MAX_ATTEMPTS = 5  # tries for one message that keeps failing while others can be read; then it is skipped
MAX_CONSECUTIVE_FAILURES = 3  # this many failures in a row mean Gmail is down: stop and try again at the next poll
_RATE_REASONS = frozenset({"rateLimitExceeded", "userRateLimitExceeded", "dailyLimitExceeded", "quotaExceeded"})
_PERMANENT_FETCH_ERRORS = frozenset({"too_large"})  # everything else (network, timeout, DNS, ...) may work next time


class ReconnectNeeded(GmailError):
    """The refresh token is no longer valid (revoked or expired): the user must connect again."""


class GmailRateLimited(GmailError):
    """Gmail asked us to slow down: stop this poll, keep everything unread for the next one."""


class GmailRefused(GmailError):
    """HTTP 400: Gmail does not accept this request (for example an expired page token)."""


class MessageTooLarge(GmailError):
    """The message exceeds the download cap: trying again cannot help."""


@dataclass
class GmailPollResult:
    queued: int = 0
    messages_read: int = 0
    skipped: int = 0  # messages given up on (too large, or failing again and again); never block the sync
    waiting: int = 0  # listed messages not read yet; the next poll continues with them
    checked: int = 0
    sender_matches: int = 0
    unsupported: int = 0
    unmatched: int = 0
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


def _is_rate_limit(data: object) -> bool:
    error = data.get("error") if isinstance(data, dict) else None
    reasons = error.get("errors") if isinstance(error, dict) else None
    return isinstance(reasons, list) and any(isinstance(r, dict) and r.get("reason") in _RATE_REASONS for r in reasons)


def _page_token(page: dict) -> str | None:
    token = page.get("nextPageToken")
    return token if isinstance(token, str) and token else None


@dataclass
class _Batch:
    """What happened to the messages of one poll."""
    postings: list[NormalizedPosting] = field(default_factory=list)
    processed: list[RetryEntry] = field(default_factory=list)
    failed: list[RetryEntry] = field(default_factory=list)
    any_read: bool = False
    stopped: bool = False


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
            reason = data.get("error", response.status) if isinstance(data, dict) else response.status
            raise GmailError("Google refused the sign-in (" + str(reason)[:40] + ").")
        refresh_token = data.get("refresh_token")
        granted = set(str(data.get("scope", "")).split())
        expected = {GMAIL_SCOPE, GMAIL_SEND_SCOPE} if entry.get("send_followups") else {GMAIL_SCOPE}
        if granted != expected:
            self._revoke_quietly(refresh_token or data.get("access_token"))
            self._set_status("error", "Google granted different Gmail permissions than requested")
            raise GmailError("Google granted different Gmail scopes than requested.")
        if not refresh_token:
            self._set_status("error", "Google returned no refresh token")
            raise GmailError("Google returned no refresh token; remove the app at myaccount.google.com and retry.")
        if entry.get("send_followups"):
            config = self._config()
            if not (config.get("enabled") and config.get("send_followups")):
                self._revoke_quietly(refresh_token)
                raise GmailError("Gmail sending permissions changed during sign-in.")
            self._svc.secrets.put("gmail:followup_refresh_token", refresh_token)
        else:
            self._svc.secrets.delete("gmail:followup_refresh_token")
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
            return None

    def _revoke_quietly(self, token: str | None) -> None:
        if not token:
            return
        try:
            self._fetcher.post(REVOKE_URL, form={"token": token})
        except FetchError:
            pass

    def _access_token(self, *, sending: bool = False) -> str:
        name = "gmail:followup_refresh_token" if sending else "gmail:refresh_token"
        refresh = self._svc.secrets.get(name)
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
        try:
            response = self._fetcher.get(url, headers={"Authorization": f"Bearer {access}"})
        except FetchError as error:
            if error.code in _PERMANENT_FETCH_ERRORS:
                raise MessageTooLarge("Gmail sent more than the size limit") from error
            raise GmailError(f"could not reach Gmail ({error.code})") from error
        if response.status == 401:
            self._set_status("needs_reconnect", RECONNECT_MESSAGE)
            raise ReconnectNeeded(RECONNECT_MESSAGE)
        if response.status == 404:
            raise LookupError(path)
        data = self._json(response.body)
        if response.status == 429 or (response.status == 403 and _is_rate_limit(data)):
            raise GmailRateLimited("Gmail asked us to slow down")
        if response.status == 400:
            raise GmailRefused("Gmail API answered 400")
        if response.status != 200:
            raise GmailError(f"Gmail API answered {response.status}")
        if not isinstance(data, dict):
            raise GmailError("Gmail API sent an unreadable answer")
        return data

    def _allowlist(self) -> list[str]:
        return [a.lower() for a in self._config().get("sender_allowlist", []) if _ADDRESS.match(a)]

    def _list_mailbox(self, access: str, allow: list[str], cursor: SyncCursor, token: str | None) -> SyncCursor:
        """Bounded full sync: recent mail of the allow-listed senders, continued from `token` when a poll hit the page cap."""
        query = {"q": f"from:({' OR '.join(allow)}) {INITIAL_WINDOW}", "maxResults": str(LIST_PAGE_SIZE)}
        for _ in range(MAX_LIST_PAGES):
            page = self._api(access, "/messages", **query, **({"pageToken": token} if token else {}))
            cursor = cursor.with_new(m.get("id") for m in page.get("messages", []) if isinstance(m, dict))
            token = _page_token(page)
            if token is None:
                break
        return replace(cursor, list_token=token)

    def _list_history(self, access: str, cursor: SyncCursor) -> SyncCursor:
        """Mail added since the stored position. At the page cap the position becomes the last record seen, not the
        mailbox's current history id, so the next poll continues exactly there."""
        query = {"startHistoryId": str(cursor.history_id), "historyTypes": "messageAdded", "maxResults": str(LIST_PAGE_SIZE)}
        token: str | None = None
        last_record: str | None = None
        for _ in range(MAX_LIST_PAGES):
            page = self._api(access, "/history", **query, **({"pageToken": token} if token else {}))
            for record in page.get("history", []):
                cursor = cursor.with_new(a.get("message", {}).get("id") for a in record.get("messagesAdded", []))
                last_record = str(record["id"]) if record.get("id") else last_record
            token = _page_token(page)
            if token is None:
                return replace(cursor, history_id=str(page.get("historyId") or cursor.history_id))
        if last_record is None:
            raise LookupError("history has no resumable position")  # the caller does a full sync instead
        return replace(cursor, history_id=last_record)

    def poll(self) -> GmailPollResult:
        """Read new alert mails and queue their postings in `inbox` (idempotent)."""
        queued = 0

        def deliver(postings: list[NormalizedPosting]) -> None:
            nonlocal queued
            queued = sum(1 for p in postings if self._inbox.add(p, client_id_for("gmail", p.url)))

        _, result = self.read_new_postings(deliver)
        result.queued = queued
        return result

    def read_new_postings(self, deliver: Callable[[list[NormalizedPosting]], None] | None = None,
                          ) -> tuple[list[NormalizedPosting], GmailPollResult]:
        """Download and parse the allow-listed senders' new mails; returns the postings (nothing is queued here).

        `deliver` runs before the sync position is saved: if it fails, the same mails are read again next time."""
        result = GmailPollResult()
        config = self._config()
        allow = self._allowlist()
        connection = self._svc.secrets.get("gmail:refresh_token")
        if not config.get("enabled") or not allow or not connection:
            return [], result  # not connected: nothing else is touched (no pending-state housekeeping either)
        try:
            self.prune_expired()
        except GmailError:
            log.warning("gmail pending-state cleanup skipped")  # housekeeping must never stop the sync
        access = self._access_token()
        cursor = self._list_new(access, allow)
        batch = self._read_batch(access, cursor.next_batch(MAX_MESSAGES_PER_POLL), allow, result)
        cursor = cursor.after_batch(batch.processed, self._still_retryable(batch, result))
        if self._svc.secrets.get("gmail:refresh_token") != connection:
            return [], result  # disconnected while we were reading: leave no trace of the sync
        if deliver is not None:
            deliver(batch.postings)
        self._store.put("gmail_state", cursor.to_config(), status="internal")
        self._report(cursor, batch, result)
        return batch.postings, result

    def _list_new(self, access: str, allow: list[str]) -> SyncCursor:
        """The stored position plus the messages that arrived since. Nothing is saved, so a failure here loses nothing."""
        row = self._store.get("gmail_state")
        cursor = SyncCursor.from_config(row.config if row else {})
        try:
            if len(cursor.queue) >= MAX_MESSAGES_PER_POLL:
                return cursor  # enough to read already: the queue stays bounded, the position stays where it is
            if cursor.history_id:
                try:
                    listed = self._list_history(access, cursor)
                    return self._continue_full_sync(access, allow, listed) if listed.list_token else listed
                except (LookupError, GmailRefused):
                    log.info("gmail history expired: falling back to a bounded full sync")
            latest = str(self._api(access, "/profile").get("historyId") or "")
            return self._list_mailbox(access, allow, replace(cursor, history_id=latest or None), None)
        except ReconnectNeeded:
            raise
        except GmailError as error:
            self._set_status("error", f"{error}; new mail will be read at the next check")
            raise

    def _continue_full_sync(self, access: str, allow: list[str], cursor: SyncCursor) -> SyncCursor:
        try:
            return self._list_mailbox(access, allow, cursor, cursor.list_token)
        except GmailRefused:
            # Gmail no longer accepts the page token. Start that listing over once (mail already read is recognised by the
            # inbox) and do not continue it again: a token that never survives until the next poll must not loop forever.
            log.warning("gmail page token expired: listing the most recent mail again")
            return replace(self._list_mailbox(access, allow, cursor, None), list_token=None)

    def _read_batch(self, access: str, entries: list[RetryEntry], allow: list[str], result: GmailPollResult) -> _Batch:
        batch = _Batch()
        failures_in_a_row = 0
        for entry in entries:
            batch.processed.append(entry)
            try:
                batch.postings.extend(self._read_message(access, entry.message_id, allow, result))
                batch.any_read = True
                failures_in_a_row = 0
            except ReconnectNeeded:
                raise  # a rejected authorisation is fatal for the whole poll; the saved position is unchanged
            except GmailRateLimited:
                batch.failed.append(entry)
                batch.stopped = True
            except GmailError as error:
                log.warning("gmail message postponed: %s", type(error).__name__)
                batch.failed.append(replace(entry, attempts=entry.attempts + 1))
                failures_in_a_row += 1
                batch.stopped = failures_in_a_row >= MAX_CONSECUTIVE_FAILURES
            if batch.stopped:
                break
        return batch

    @staticmethod
    def _still_retryable(batch: _Batch, result: GmailPollResult) -> list[RetryEntry]:
        """Attempts count only when Gmail served other messages in the same poll: an outage uses up nobody's attempts."""
        before = {e.message_id: e.attempts for e in batch.processed}
        if not batch.any_read:
            return [replace(e, attempts=before[e.message_id]) for e in batch.failed]
        kept = [e for e in batch.failed if e.attempts < MAX_ATTEMPTS]
        given_up = len(batch.failed) - len(kept)
        if given_up:
            result.skipped += given_up
            log.warning("gmail: gave up on %d message(s) after %d attempts", given_up, MAX_ATTEMPTS)
        return kept

    def _report(self, cursor: SyncCursor, batch: _Batch, result: GmailPollResult) -> None:
        result.waiting = len(cursor.queue) + len(cursor.retry)
        note = f"{result.waiting} message(s) will be read at the next check" if result.waiting else None
        if batch.stopped:
            self._set_status("error", f"Gmail is temporarily unavailable; {note}")
        else:
            self._set_status("ok", note, ok=True)

    def _read_message(self, access: str, message_id: str, allow: list[str], result: GmailPollResult) -> list[NormalizedPosting]:
        """Postings of one mail. Raises GmailError when the download failed and should be tried again."""
        try:
            meta = self._api(access, f"/messages/{message_id}", format="metadata", metadataHeaders=["From", "Authentication-Results"])
            header_list = meta.get("payload", {}).get("headers", [])
            headers = {h.get("name", "").lower(): h.get("value", "") for h in reversed(header_list)}  # first occurrence wins
            from_address = parseaddr(headers.get("from", ""))[1].lower()
            result.checked += 1
            if from_address not in allow:
                return []
            result.sender_matches += 1
            if not _trusted_sender(meta, header_list, from_address):
                result.untrusted += 1
                return []
            raw = self._api(access, f"/messages/{message_id}", format="raw").get("raw", "")
            data = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
            mail = parse_eml(data)
        except MessageTooLarge:
            result.skipped += 1
            log.warning("gmail message skipped: too large")
            return []
        except (LookupError, EmlRejected, ValueError):
            return []  # deleted meanwhile, or not a readable mail
        if mail.sender != from_address or mail.sender not in allow:
            return []
        result.messages_read += 1
        if not supports_sender(mail.sender, self._templates):
            result.unsupported += 1
            return []
        postings = parse_alert_mail(mail, origin="gmail", templates=self._templates)
        if not postings:
            result.unmatched += 1
        return postings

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
        self._svc.secrets.delete("gmail:followup_refresh_token")
        self._store.delete("gmail_oauth")  # first the states, so a late callback finds nothing to claim
        self._store.delete("gmail_state")
        self.forget_pending_secret()


__all__ = ["CallbackOutcome", "GMAIL_SCOPE", "GmailError", "GmailIntegration", "GmailPollResult", "ReconnectNeeded"]
