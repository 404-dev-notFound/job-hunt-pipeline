"""A fake Google (OAuth token endpoint + Gmail API) for the Gmail tests. Fictional mailbox only."""
from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Callable
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

SAMPLES = Path(__file__).parent / "samples"
READONLY = "https://www.googleapis.com/auth/gmail.readonly"


def alert_mail(sender: str, sample: str = "linkedin_alert.html", subject: str = "alert", marker: str = "") -> bytes:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, "me@example.org", subject
    msg.set_content("plain " + marker)
    msg.add_alternative((SAMPLES / sample).read_text(encoding="utf-8") + f"<p>{marker}</p>", subtype="html")
    return msg.as_bytes()


class FakeGoogle:
    def __init__(self, client_id="cid.apps.example.com", client_secret="csecret") -> None:
        self.client_id, self.client_secret = client_id, client_secret
        self.challenge: str | None = None
        self.redirect_uri: str | None = None
        self.codes: dict[str, str] = {}
        self.last_verifier = ""
        self.refresh_token = "example-refresh-token"
        self.granted_scope = READONLY
        self.messages: dict[str, bytes] = {}
        self.history_id = 1000
        self.history: list[tuple[int, str]] = []
        self.history_404 = False
        self.page_size: int | None = None  # caps the page size of both lists; None answers everything at once
        self.expired_page_tokens: set[str] = set()
        self.invalid_grant = False
        self.raw_fetches: list[str] = []
        self.meta: dict[str, dict] = {}  # message id -> {labels, auth, from}: overrides for the metadata answer
        self.failing: dict[str, int] = {}  # message id -> HTTP status to answer instead of the message
        self.fail_with: Callable[[httpx.Request], httpx.Response | None] = lambda request: None  # answer or raise instead
        self.requests: list[tuple[str, str]] = []
        self.revoked: list[str] = []
        self.revoke_status = 200

    def begin_auth(self, auth_url: str) -> dict[str, str]:
        query = {k: v[0] for k, v in parse_qs(urlsplit(auth_url).query).items()}
        self.challenge, self.redirect_uri = query["code_challenge"], query["redirect_uri"]
        code = "4/0code-" + query["state"][:6]
        self.codes[code] = query["client_id"]
        return {"code": code, **query}

    def add_message(self, message_id: str, raw: bytes) -> None:
        self.messages[message_id] = raw
        self.history_id += 1
        self.history.append((self.history_id, message_id))

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = urlsplit(str(request.url))
        host = request.headers["host"]
        self.requests.append((host, url.path))
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        failure = self.fail_with(request)
        if failure is not None:
            return failure
        if host == "oauth2.googleapis.com" and url.path == "/token":
            return self._token(parse_qs(request.content.decode()))
        if host == "oauth2.googleapis.com" and url.path == "/revoke":
            self.revoked.append(parse_qs(request.content.decode())["token"][0])
            return httpx.Response(self.revoke_status, json={})
        if host != "gmail.googleapis.com" or "authorization" not in request.headers:
            return httpx.Response(401, json={"error": {"code": 401}})
        if request.headers["authorization"] != "Bearer access-fictional":
            return httpx.Response(401, json={"error": {"code": 401}})
        path = url.path.removeprefix("/gmail/v1/users/me")
        if path == "/profile":
            return httpx.Response(200, json={"historyId": str(self.history_id)})
        if path == "/messages":
            return self._page(query, "messages", [{"id": m} for m in self.messages], {})
        if path.startswith("/messages/"):
            return self._message(path.rsplit("/", 1)[1], query, url.query)
        if path == "/history":
            if self.history_404:
                return httpx.Response(404, json={"error": {"code": 404}})
            start = int(query["startHistoryId"])
            added = [{"id": str(hid), "messagesAdded": [{"message": {"id": m}}]} for hid, m in self.history if hid > start]
            return self._page(query, "history", added, {"historyId": str(self.history_id)})
        return httpx.Response(404, json={})

    def _page(self, query: dict[str, str], name: str, items: list[dict], extra: dict[str, str]) -> httpx.Response:
        """One page of a list. As at Google, `historyId` is always the mailbox's CURRENT id, also on a middle page."""
        if query.get("pageToken") in self.expired_page_tokens:
            return httpx.Response(400, json={"error": {"code": 400, "message": "Invalid pageToken"}})
        size = min(int(query.get("maxResults", "100")), self.page_size or len(items) or 1)
        start = int(query.get("pageToken", "page-0").removeprefix("page-"))
        body = {name: items[start:start + size], **extra}
        if start + size < len(items):
            body["nextPageToken"] = f"page-{start + size}"
        return httpx.Response(200, json=body)

    def _token(self, form: dict[str, list[str]]) -> httpx.Response:
        grant = form["grant_type"][0]
        if form["client_id"][0] != self.client_id or form["client_secret"][0] != self.client_secret:
            return httpx.Response(401, json={"error": "invalid_client"})
        if grant == "authorization_code":
            verifier = form["code_verifier"][0]
            self.last_verifier = verifier
            digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            if digest != self.challenge or form["redirect_uri"][0] != self.redirect_uri or form["code"][0] not in self.codes:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"access_token": "access-fictional", "refresh_token": self.refresh_token,
                                             "expires_in": 3599, "scope": self.granted_scope, "token_type": "Bearer"})
        if grant == "refresh_token":
            if self.invalid_grant or form["refresh_token"][0] != self.refresh_token:
                return httpx.Response(400, json={"error": "invalid_grant", "error_description": "Token has been expired or revoked."})
            return httpx.Response(200, json={"access_token": "access-fictional", "expires_in": 3599,
                                             "scope": self.granted_scope, "token_type": "Bearer"})
        return httpx.Response(400, json={"error": "unsupported_grant_type"})

    def _message(self, message_id: str, query: dict[str, str], raw_query: str) -> httpx.Response:
        raw = self.messages.get(message_id)
        if message_id in self.failing:
            return httpx.Response(self.failing[message_id], json={})
        if raw is None:
            return httpx.Response(404, json={})
        if query.get("format") == "metadata":
            from email import message_from_bytes

            sender = message_from_bytes(raw)["From"]
            override = self.meta.get(message_id, {})
            headers = [{"name": "From", "value": override.get("from", sender)}]
            domain = str(sender).rpartition("@")[2].strip("> ").lower()
            auth = override.get("auth", f"mx.google.com; dkim=pass header.i=@{domain}; spf=pass; dmarc=pass (p=REJECT sp=REJECT dis=NONE) header.from={domain}")
            headers += [{"name": "Authentication-Results", "value": a} for a in ([auth] if isinstance(auth, str) else auth or [])]
            return httpx.Response(200, json={"id": message_id, "labelIds": override.get("labels", ["INBOX"]), "payload": {"headers": headers}})
        self.raw_fetches.append(message_id)
        return httpx.Response(200, json={"id": message_id, "raw": base64.urlsafe_b64encode(raw).decode()})


def dump(obj) -> str:
    return json.dumps(obj, default=str)
