"""Google Alerts RSS/Atom source (T1, default, no OAuth).

Feeds are fetched through SafeFetcher (worker only) and parsed with defusedxml with DTDs and entities
forbidden, so XXE and entity-expansion bombs yield an empty result. Entry text is HTML in the feed: it is
reduced to data. Google wraps result links in `google.com/url?...&url=<target>`; the target is unwrapped and
must itself be a public https URL, tracking parameters of the wrapper are dropped.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from contracts.models import NormalizedPosting
from jhp.integrations.postings import PostingError, build_posting, client_id_for
from jhp.integrations.safe_http import FetchError, SafeFetcher
from jhp.integrations.store import InboxWriter
from jhp.integrations.textutil import html_to_text
from jhp.integrations.urls import unwrap_google_redirect

MAX_ENTRIES_PER_FEED = 100
MAX_FEEDS = 50
SOURCE_LABEL = "Google Alerts"
_ATOM = "{http://www.w3.org/2005/Atom}"
_SPLIT = re.compile(r"\s+(?:-|\||\u2013|\u2014|at|@)\s+")


def _text(element, *names: str) -> str:
    for name in names:
        found = element.find(name)
        if found is not None and found.text:
            return found.text
    return ""


def _date(value: str) -> datetime | None:
    value = value.strip()
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        pass
    try:
        parsed = parsedate_to_datetime(value)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError, IndexError):
        return None


def _title_and_company(raw_title: str, url: str) -> tuple[str, str]:
    title = html_to_text(raw_title, max_chars=400).replace("\n", " ")
    parts = _SPLIT.split(title, maxsplit=1) if title else []
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        return parts[0].strip(), parts[1].strip()
    return title, urlsplit(url).hostname or "unknown"


def _entries(root) -> list[tuple[str, str, str, str]]:
    """(title, link, body, date) for Atom entries and RSS items."""
    found = []
    for entry in root.iter(f"{_ATOM}entry"):
        link = ""
        for candidate in entry.findall(f"{_ATOM}link"):
            if candidate.get("rel", "alternate") == "alternate" and candidate.get("href"):
                link = candidate.get("href", "")
                break
        found.append((_text(entry, f"{_ATOM}title"), link, _text(entry, f"{_ATOM}content", f"{_ATOM}summary"),
                      _text(entry, f"{_ATOM}published", f"{_ATOM}updated")))
    for item in root.iter("item"):
        found.append((_text(item, "title"), _text(item, "link"), _text(item, "description"), _text(item, "pubDate")))
    return found


def parse_feed(data: bytes, origin: str = "alerts_rss") -> list[NormalizedPosting]:
    if not data.strip():
        return []
    try:
        root = ElementTree.fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (DefusedXmlException, ElementTree.ParseError, ValueError):
        return []
    postings = []
    for raw_title, link, body, date in _entries(root)[:MAX_ENTRIES_PER_FEED]:
        url = unwrap_google_redirect(link)
        if url is None:
            continue
        title, company = _title_and_company(raw_title, url)
        try:
            postings.append(build_posting(
                origin="alerts_rss", source_label=SOURCE_LABEL, title=title, company=company, url=url,
                description=html_to_text(body), posted_at=_date(date)))
        except PostingError:
            continue
    return postings


@dataclass
class PollResult:
    queued: int = 0
    seen: int = 0
    errors: list[str] = field(default_factory=list)


class AlertsRssSource:
    def __init__(self, fetcher: SafeFetcher, inbox: InboxWriter) -> None:
        self._fetcher = fetcher
        self._inbox = inbox

    def _fetch_all(self, feeds: list[str]) -> tuple[list[NormalizedPosting], list[str]]:
        postings: list[NormalizedPosting] = []
        errors: list[str] = []
        for number, url in enumerate(feeds[:MAX_FEEDS], start=1):
            try:
                result = self._fetcher.get(url, headers={"Accept": "application/atom+xml, application/rss+xml, text/xml"})
            except FetchError as error:
                errors.append(f"feed {number}: {error.code}")
                continue
            if result.status != 200:
                errors.append(f"feed {number}: http {result.status}")
                continue
            postings.extend(parse_feed(result.body))
        return postings, errors

    def poll(self, feeds: list[str]) -> list[NormalizedPosting]:
        """AlertsSource.poll: the postings of every feed (errors are skipped here; use poll_into_inbox for them)."""
        return self._fetch_all(feeds)[0]

    def poll_into_inbox(self, feeds: list[str]) -> PollResult:
        postings, errors = self._fetch_all(feeds)
        queued = sum(1 for p in postings if self._inbox.add(p, client_id_for("alerts_rss", p.url)))
        return PollResult(queued=queued, seen=len(postings), errors=errors)
