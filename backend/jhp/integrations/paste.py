"""Paste-the-text (T0): turn the text of a posting the user copied into a NormalizedPosting.

Labelled lines ("Title:", "Company:", "Location:") win; otherwise the first line is the title and
"... at <Company>" names the company. The first public https URL in the text is used as the posting URL;
without one a stable placeholder host is used (`pasted.invalid`, an unresolvable name), so the posting is
still tracked but cannot be opened as an application link.
"""
from __future__ import annotations

import hashlib
import re

from contracts.models import NormalizedPosting
from jhp.integrations.postings import PostingError, build_posting
from jhp.integrations.textutil import html_to_text
from jhp.integrations.urls import clean_https_url

MAX_PASTE_CHARS = 60000
PLACEHOLDER_HOST = "pasted.invalid"
SOURCE_LABEL = "Pasted text"
UNKNOWN_COMPANY = "Unknown company"
_LABEL = re.compile(r"^\s*(title|job title|role|company|employer|location)\s*[:\-]\s*(.+?)\s*$", re.I)
_AT_COMPANY = re.compile(r"^(?P<title>.{3,200}?)\s+(?:at|@|-|\|)\s+(?P<company>[^\n]{2,100})$")
_URL = re.compile(r"https://[^\s<>\"']{4,2048}")


class PasteError(ValueError):
    """The pasted text cannot become a posting."""


def _first_public_url(text: str) -> str | None:
    for match in _URL.finditer(text):
        cleaned = clean_https_url(match.group(0).rstrip(".,;:)]"))
        if cleaned:
            return cleaned
    return None


def posting_from_text(text: str) -> NormalizedPosting:
    plain = html_to_text(text, max_chars=MAX_PASTE_CHARS)
    if not plain.strip():
        raise PasteError("nothing to import: the text is empty")
    labels: dict[str, str] = {}
    for line in plain.splitlines()[:30]:
        match = _LABEL.match(line)
        if match:
            labels.setdefault(match.group(1).lower(), match.group(2))
    first_line = plain.splitlines()[0]
    title = labels.get("title") or labels.get("job title") or labels.get("role")
    company = labels.get("company") or labels.get("employer")
    if not title:
        at = _AT_COMPANY.match(first_line)
        title = at.group("title") if at else first_line
        company = company or (at.group("company") if at else None)
    url = _first_public_url(plain) or f"https://{PLACEHOLDER_HOST}/{hashlib.sha256(plain.encode('utf-8')).hexdigest()[:32]}"
    try:
        return build_posting(
            origin="paste", source_label=SOURCE_LABEL, title=title, company=company or UNKNOWN_COMPANY, url=url,
            description=plain, location=labels.get("location"),
        )
    except PostingError as error:
        raise PasteError(str(error)) from error
