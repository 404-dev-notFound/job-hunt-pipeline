"""Check the exact Gmail thread and send a single reply to its original recipient."""
from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import getaddresses

from jhp.integrations.gmail import API, GmailError, GmailIntegration

GMAIL_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")


class DeliveryUncertain(GmailError):
    """Gmail may already have accepted a send. Do not attempt it again automatically."""


@dataclass(frozen=True)
class Thread:
    id: str
    message_id: str
    subject: str
    recipient: str
    continued: bool


class GmailFollowUps(GmailIntegration):
    def access_for_sending(self) -> str:
        self.require_sending_enabled()
        return self._access_token(sending=True)

    def require_sending_enabled(self) -> None:
        row = self._store.get("gmail")
        if not (row and row.status == "ok" and row.config.get("enabled") and row.config.get("send_followups")
                and self._svc.secrets.get("gmail:followup_refresh_token")):
            raise GmailError("Gmail follow-up sending is disabled or needs reconnecting.")

    def check_thread(self, access: str, message_id: str, recipient: str) -> Thread:
        address = Address(addr_spec=recipient)
        if address.addr_spec != recipient or not address.username:
            raise GmailError("The contact email is invalid.")
        needle = message_id.strip("<>")
        found = self._api(access, "/messages", q=f"in:sent rfc822msgid:{needle}", maxResults="2")
        matches = found.get("messages") or []
        if len(matches) != 1 or found.get("nextPageToken"):
            raise GmailError("The original sent message could not be identified uniquely.")
        thread_id, original_id = matches[0].get("threadId", ""), matches[0].get("id", "")
        if not GMAIL_ID.fullmatch(thread_id) or not GMAIL_ID.fullmatch(original_id):
            raise GmailError("Gmail returned an invalid thread identifier.")
        thread = self._api(access, f"/threads/{thread_id}", format="metadata",
                           metadataHeaders=["To", "Subject", "Message-ID"])
        messages = thread.get("messages") or []
        index = next((i for i, m in enumerate(messages) if m.get("id") == original_id), None)
        if index is None:
            raise GmailError("The original message is missing from the thread.")
        original = messages[index]
        headers = {h["name"].lower(): h["value"] for h in original.get("payload", {}).get("headers", [])}
        to_addresses = [email.casefold() for _, email in getaddresses([headers.get("to", "")])]
        if ("SENT" not in original.get("labelIds", []) or to_addresses != [recipient.casefold()]
                or headers.get("message-id", "").strip("<>") != needle):
            raise GmailError("The original message does not match the saved recipient.")
        subject = headers.get("subject", "")
        if not subject or len(subject) > 500 or any(ord(c) < 32 for c in subject):
            raise GmailError("The original message needs a valid subject.")
        return Thread(thread_id, f"<{needle}>", subject, recipient, index + 1 < len(messages))

    def send_reply(self, access: str, thread: Thread, body: str) -> None:
        self.require_sending_enabled()
        message = EmailMessage()
        message["To"] = thread.recipient
        message["Subject"] = thread.subject
        message["In-Reply-To"] = thread.message_id
        message["References"] = thread.message_id
        message.set_content(body)
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")
        response = self._fetcher.post(f"{API}/messages/send", headers={"Authorization": f"Bearer {access}"},
                                      json={"threadId": thread.id, "raw": raw})
        if response.status >= 500 or 300 <= response.status < 400:
            raise DeliveryUncertain("Gmail delivery could not be confirmed.")
        if response.status != 200:
            raise GmailError(f"Gmail rejected the follow-up ({response.status}).")
        data = self._json(response.body)
        if not isinstance(data, dict) or not data.get("id") or data.get("threadId") != thread.id:
            raise DeliveryUncertain("Gmail delivery could not be confirmed in the original thread.")
