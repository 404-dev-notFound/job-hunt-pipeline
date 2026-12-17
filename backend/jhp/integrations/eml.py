"""Hardened RFC 5322 parsing for alert e-mails (.eml uploads and Gmail message bodies).

Limits: the file size, the number of MIME parts, the nesting depth and the decoded size of every body are
capped. The part tree is walked iteratively (no recursion), `message/rfc822` and every attachment are skipped,
and only text/plain and text/html bodies are decoded. Nothing is rendered, saved or executed.
"""
from __future__ import annotations

from dataclasses import dataclass
from email import policy
from email.message import Message
from email.parser import BytesParser
from email.utils import parseaddr

from jhp.integrations.textutil import clean_text, html_to_text

MAX_EML_BYTES = 5 * 1024 * 1024
MAX_PARTS = 50
MAX_DEPTH = 6
MAX_BODY_CHARS = 1_000_000
MAX_HEADER_CHARS = 300


class EmlRejected(ValueError):
    """The file is not an acceptable alert mail; the message is safe to show to the user."""


@dataclass(frozen=True)
class ParsedEmail:
    sender: str          # bare lowercase address, "" when the From header is not a plain address
    subject: str         # single line, control characters removed
    text: str            # concatenated text/plain bodies
    html_raw: str        # concatenated text/html bodies (for anchor extraction only; never stored)
    html_text: str       # the html bodies reduced to visible text


def _one_line(value: object) -> str:
    return " ".join(clean_text(str(value or "")).split())[:MAX_HEADER_CHARS]


def _sender(message: Message) -> str:
    address = parseaddr(_one_line(message.get("From", "")))[1].strip().lower()
    local, _, domain = address.rpartition("@")
    if not local or not domain or any(c in address for c in " <>\"'(),;:\\"):
        return ""
    return address


def _body(part: Message) -> str:
    try:
        content = part.get_content()
    except (LookupError, UnicodeError, ValueError, AssertionError):
        payload = part.get_payload(decode=True)
        content = payload.decode("utf-8", errors="replace") if isinstance(payload, bytes) else ""
    return content[:MAX_BODY_CHARS] if isinstance(content, str) else ""


def _is_attachment(part: Message) -> bool:
    return (part.get_content_disposition() or "").lower() == "attachment" or part.get_filename() is not None


def parse_eml(data: bytes) -> ParsedEmail:
    if len(data) > MAX_EML_BYTES:
        raise EmlRejected("file too large")
    if not data.strip():
        raise EmlRejected("file is empty")
    try:
        root = BytesParser(policy=policy.default).parsebytes(data)
    except (RecursionError, ValueError, UnicodeError, LookupError) as error:
        raise EmlRejected("not a readable e-mail") from error

    texts: list[str] = []
    htmls: list[str] = []
    seen = 0
    stack: list[tuple[Message, int]] = [(root, 0)]
    try:
        while stack and seen < MAX_PARTS:
            part, depth = stack.pop()
            seen += 1
            ctype = part.get_content_type()
            if part.is_multipart():
                if depth + 1 <= MAX_DEPTH and not ctype.startswith("message/"):
                    # reversed so the first child is handled first
                    stack.extend((child, depth + 1) for child in reversed(part.get_payload()))
                continue
            if _is_attachment(part):
                continue
            if ctype == "text/plain":
                texts.append(_body(part))
            elif ctype == "text/html":
                htmls.append(_body(part))
    except RecursionError as error:
        raise EmlRejected("message structure too deep") from error

    html_raw = "\n".join(htmls)[:MAX_BODY_CHARS]
    return ParsedEmail(
        sender=_sender(root),
        subject=_one_line(root.get("Subject", "")),
        text=clean_text("\n".join(texts))[:MAX_BODY_CHARS],
        html_raw=html_raw,
        html_text=html_to_text(html_raw),
    )


__all__ = ["EmlRejected", "ParsedEmail", "parse_eml", "MAX_EML_BYTES", "MAX_PARTS", "MAX_DEPTH"]
