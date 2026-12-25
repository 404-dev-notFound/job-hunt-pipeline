"""Fetch the text of ONE job's posting through the scanner sidecar and store it (the pipeline's `describe` step).

The worker never opens the page itself: the scanner is the only component with internet access and applies the SSRF guard,
robots.txt, size caps and time limits. What comes back is hostile data: it goes through the same ingest guard as scanned
text (SqlIngestService.attach_description) before it is stored, and again before every model call.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from urllib.parse import urlsplit

from sqlalchemy import Engine, func, select

from contracts import tables
from contracts.models import FetchPostingResponse
from contracts.ports import ScannerClient
from jhp.domain.description import (
    MIN_DESCRIPTION_CHARS,
    NO_DESCRIPTION_FOUND,
    has_description,
    same_role,
    text_from_whole_page,
)
from jhp.domain.ingest import SqlIngestService
from jhp.integrations.paste import SOURCE_LABEL as PASTED_LABEL
from jhp.pipeline.ports import DescribeOutcome, NetLogSink
from jhp.sources.scanner_client import ScannerError

log = logging.getLogger("jhp.sources")
HOST_SPACING_S = 2.0
WHOLE_PAGE = "whole_page"  # trust flag of scanner/lib/fetch-posting.mjs: menus and footers are in the text
PASTED_SCAN_LIMIT = 200


class PostingDescriber:
    def __init__(self, engine: Engine, scanner: ScannerClient, ingest: SqlIngestService, netlog: NetLogSink | None = None,
                 sleep: Callable[[float], None] = time.sleep, monotonic: Callable[[], float] = time.monotonic) -> None:
        self.engine, self.scanner, self.ingest, self.netlog = engine, scanner, ingest, netlog
        self._sleep, self._monotonic = sleep, monotonic
        self._last: dict[str, float] = {}

    def describe(self, job_id: str) -> DescribeOutcome:
        j, p = tables.jobs, tables.postings
        with self.engine.connect() as conn:
            row = conn.execute(select(p.c.id, p.c.url, p.c.role, p.c.description_text)
                               .select_from(j.join(p, p.c.id == j.c.posting_id)).where(j.c.job_id == job_id)).first()
        if row is None:
            return DescribeOutcome("unavailable", "no_page")
        if has_description(row.description_text):
            return DescribeOutcome("described")
        try:
            reason = self._fetch(row.id, row.url or "", row.role or "")
        except ScannerError as error:
            if error.code is None:  # the sidecar itself is down: that says nothing about the posting
                return DescribeOutcome("scanner_down", "scanner_unreachable")
            reason = error.code
        if reason is None:
            return DescribeOutcome("described")
        self.ingest.postings.mark_description_unavailable(row.id, reason)
        return DescribeOutcome("unavailable", reason)

    def adopt_pasted(self) -> int:
        """Jobs without a description whose text the user pasted as a posting of its own (no link in the text, so it was
        matched by employer and title): the pasted text becomes the job's description. Only the user's own paste counts;
        another page that merely names the same job never does."""
        j, s = tables.jobs, tables.job_sources
        own, pasted = tables.postings.alias("own"), tables.postings.alias("pasted")
        short = func.length(func.coalesce(own.c.description_text, "")) < MIN_DESCRIPTION_CHARS
        query = (select(own.c.id, pasted.c.description_text)
                 .select_from(j.join(own, own.c.id == j.c.posting_id).join(s, s.c.job_id == j.c.job_id).join(pasted, pasted.c.url == s.c.url))
                 .where(j.c.status == "Needs scoring", short, s.c.label == PASTED_LABEL, s.c.source_id.is_(None),
                        func.length(pasted.c.description_text) >= MIN_DESCRIPTION_CHARS)
                 .order_by(pasted.c.id.desc()).limit(PASTED_SCAN_LIMIT))
        with self.engine.connect() as conn:
            found = {row.id: row.description_text for row in reversed(conn.execute(query).all())}
        return sum(self.ingest.attach_description(posting_id, text, None) is None for posting_id, text in found.items())

    # ------------------------------------------------------------------ internals
    def _fetch(self, posting_id: int, url: str, role: str) -> str | None:
        host = (urlsplit(url).hostname or "").lower()
        if not host or host.endswith(".invalid"):  # pasted text without a link
            return "no_page"
        self._wait_for(host)
        try:
            response = self.scanner.fetch_posting(url)
        except ScannerError as error:
            if error.code is not None:
                self._record(host, error.code, 0)
            raise
        finally:
            self._last[host] = self._monotonic()
        for hit in response.fetch_meta.hosts:
            self._record(hit.host, hit.status, hit.bytes)
        text = self._text(response, url, role)
        if text is None:
            return "different_page" if self._moved(response, url, role) else NO_DESCRIPTION_FOUND
        return self.ingest.attach_description(posting_id, text, response.job.descriptionHtmlRaw)

    @staticmethod
    def _moved(response: FetchPostingResponse, url: str, role: str) -> bool:
        return response.fetch_meta.final_url.split("#")[0] != url.split("#")[0] and not same_role(role, response.job.title)

    def _text(self, response: FetchPostingResponse, url: str, role: str) -> str | None:
        text = response.job.descriptionText
        if self._moved(response, url, role):
            return None
        if response.job.trust is not None and WHOLE_PAGE in response.job.trust.flags:
            return text_from_whole_page(text, role)
        return text if has_description(text) else None

    def _wait_for(self, host: str) -> None:
        last = self._last.get(host)
        wait = 0.0 if last is None else last + HOST_SPACING_S - self._monotonic()
        if wait > 0:
            self._sleep(wait)

    def _record(self, host: str, status: str, size: int) -> None:
        if self.netlog is None:
            return
        try:
            self.netlog.record("scanner", host, "job_source", status[:40], size)
        except Exception:
            log.exception("network_log relay failed")
