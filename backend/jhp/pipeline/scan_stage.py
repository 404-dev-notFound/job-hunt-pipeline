"""Default scan stage: stream the scanner, land job lines through the PostingSink, relay `net` lines.

WP2's scan_step may replace this through the ScanStage port; both honour the same rules: a malformed line or
one bad posting is counted and skipped, one failing source never fails the scan, 429 is not a failure.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from uuid import uuid4

from pydantic import ValidationError

from contracts.models import NormalizedPosting, ScanRequest, ScannerJobLine, ScannerNetLine, ScanSource, SourceResultLine
from contracts.ports import ScannerClient
from jhp.pipeline.ports import NetLogSink, PostingSink, ScanSummary

log = logging.getLogger("jhp.pipeline")
HEALTHY = frozenset({"reachable", "empty", "partial", "unverified_zero", "rate_limited"})
MAX_POSTINGS_PER_SCAN = 5000
DEFAULT_LOOKBACK_DAYS = 10


def to_normalized(line: ScannerJobLine, label: str) -> NormalizedPosting:
    job = line.job
    return NormalizedPosting(
        origin="scanner", source_id=line.source_id, source_label=label[:80], title=job.title, company=job.company,
        url=job.url, apply_url=job.applyUrl, location=job.location, country=job.country, workplace=job.workplaceType,
        remote_scope=job.remoteScope, posted_at=job.postedAt, closes_at=job.closesAt, requisition_id=job.requisitionId,
        listing_identity=job.listingIdentity, salary=job.salary, language=job.language,
        description_text=job.descriptionText, description_html_raw=job.descriptionHtmlRaw, trust=job.trust)


class ScannerScanStage:
    def __init__(self, scanner: ScannerClient, sources: Callable[[], list[ScanSource]], sink: PostingSink,
                 netlog: NetLogSink | None = None, budget_s: int = 600, since_days: int = DEFAULT_LOOKBACK_DAYS) -> None:
        self.scanner, self.sources, self.sink, self.netlog = scanner, sources, sink, netlog
        self.budget_s, self.since_days = budget_s, since_days

    def run(self, run_id: int) -> ScanSummary:
        sources = self.sources()
        if not sources:
            return ScanSummary(notes=("scan: no enabled sources",))
        labels = {s.source_id: s.provider for s in sources}
        request = ScanRequest(scan_id=uuid4(), budget_s=self.budget_s, since_days=self.since_days, sources=sources[:1000])
        postings = skipped = ok = failed = 0
        for line in self.scanner.scan(request):
            if isinstance(line, ScannerJobLine):
                if postings >= MAX_POSTINGS_PER_SCAN:
                    skipped += 1
                    continue
                try:
                    self.sink.add(to_normalized(line, labels.get(line.source_id, "scanner")))
                    postings += 1
                except (ValidationError, ValueError):
                    skipped += 1
            elif isinstance(line, ScannerNetLine):
                self._relay(line)
            elif isinstance(line, SourceResultLine):
                ok, failed = (ok + 1, failed) if line.status in HEALTHY else (ok, failed + 1)
        return ScanSummary(sources_ok=ok, sources_failed=failed, postings=postings, skipped_lines=skipped)

    def _relay(self, line: ScannerNetLine) -> None:
        if self.netlog is None:
            return
        try:
            self.netlog.record("scanner", line.host, line.purpose, line.status, line.bytes)
        except Exception:
            log.exception("network_log relay failed")
