"""The pipeline's scan step (WP2 owns it, WP11 wires it): ask the scanner, land postings in `inbox`, keep source health.

Implements `jhp.pipeline.ports.ScanStage`. For one run it sends the enabled sources to the scanner sidecar and reads
the NDJSON stream:
  * `job` lines become NormalizedPostings written to `inbox` through the PostingSink (idempotent per URL); a line that
    does not validate is counted and skipped, one bad posting never stops the scan;
  * `net` lines are relayed to `network_log` (host only) through the NetLogSink;
  * `source_result` lines update the source's health (SourcesStore.record_result: 429 is not a failure, N consecutive
    failures disable the source with the reason recorded; a source the scan never got to is left alone). Only the first result of a source that was in the request
    counts: the scanner handles hostile pages, so it must not be able to switch off other sources;
  * the same line becomes a row of the scan's history (ScanResultsStore), which the Activity page shows;
  * the cycle (sources total/ok/failed, postings not seen in an earlier scan) is written to `scan_cycles`.
The scanner being unreachable raises; the pipeline records the step as failed and the run goes on.
Posting text from the scanner is hostile data: nothing here reads it, WP3's ingest guard does.
"""
from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable
from uuid import uuid4

from pydantic import ValidationError

from contracts.models import ScannerJobLine, ScannerNetLine, ScanRequest, SourceResultLine
from contracts.ports import ScannerClient
from jhp.pipeline.ports import NetLogSink, PostingSink, ScanSummary
from jhp.pipeline.scan_stage import MAX_POSTINGS_PER_SCAN, to_normalized
from jhp.sources.results import ScannedSource, ScanResultsStore
from jhp.sources.store import HEALTHY, NOT_A_FAILURE, SourcesStore

log = logging.getLogger("jhp.sources")
MAX_SOURCES_PER_SCAN = 1000
NAMED_SOURCES = 4
SCAN_BUDGET_S = 1200  # whole boards at one request per second and host: long enough for every seeded source
NOT_REACHED = frozenset({"run-budget", "host-budget"})  # the scan ran out before the source: nothing is known about it


class SourceScanStage:
    def __init__(self, scanner: ScannerClient, store: SourcesStore, sink: PostingSink, netlog: NetLogSink | None = None,
                 budget_s: int = SCAN_BUDGET_S, since_days: int = 3, prepare: Callable[[], object] | None = None,
                 results: ScanResultsStore | None = None) -> None:
        self.scanner, self.store, self.sink, self.netlog = scanner, store, sink, netlog
        self.prepare = prepare  # runs before each scan (e.g. apply the wizard's source choices)
        self.results = results  # None: no per-source history is kept
        self.budget_s, self.since_days = budget_s, since_days

    def run(self, run_id: int) -> ScanSummary:
        if self.prepare is not None:
            self.prepare()
        sources = self.store.scannable()[:MAX_SOURCES_PER_SCAN]
        if not sources:
            return ScanSummary(notes=("scan: no enabled sources",))
        labels = {s.source_id: s.provider for s in sources}
        names = {s.source_id: str(s.entry.get("name") or s.provider) for s in sources}
        scanned = {s.source_id: ScannedSource(s.source_id, names[s.source_id], s.provider) for s in sources}
        request = ScanRequest(scan_id=uuid4(), budget_s=self.budget_s, since_days=self.since_days, sources=sources)
        cycle = self.store.start_cycle(run_id, len(sources))
        postings = new = skipped = ok = rate_limited = 0
        awaited = set(labels)
        new_from: Counter[int] = Counter()
        failed: list[dict[str, str]] = []
        cut_short: list[SourceResultLine] = []
        not_reached: list[int] = []
        try:
            for line in self.scanner.scan(request):
                if isinstance(line, ScannerJobLine):
                    landed = self._land(line, labels, new)
                    postings, new, skipped = postings + (landed is not None), new + bool(landed), skipped + (landed is None)
                    new_from[line.source_id] += bool(landed)
                elif isinstance(line, ScannerNetLine):
                    self._relay(line)
                elif isinstance(line, SourceResultLine):
                    if line.source_id not in awaited:
                        skipped += 1
                        continue
                    awaited.remove(line.source_id)
                    if line.pages_read == 0 and line.truncation_reason in NOT_REACHED:
                        not_reached.append(line.source_id)
                        continue
                    kind = self._result(line)
                    if self.results is not None:
                        self.results.record(cycle, run_id, scanned[line.source_id], line, new_from[line.source_id])
                    ok, rate_limited = ok + (kind == "ok"), rate_limited + (kind == "limited")
                    if line.status == "partial" or line.truncated:
                        cut_short.append(line)
                    if kind == "failed":
                        failed.append({"source_id": str(line.source_id), "status": line.status})
        finally:
            self.store.finish_cycle(cycle, ok + rate_limited, failed, new)
            if self.results is not None:
                self.results.record_not_reached(cycle, run_id, [scanned[source_id] for source_id in sorted(awaited.union(not_reached))])
                self.results.prune()
        notes = self._notes(rate_limited, [self._cut_label(names[line.source_id], line) for line in cut_short],
                            [names[source_id][:40] for source_id in not_reached], new)
        return ScanSummary(sources_ok=ok + rate_limited, sources_failed=len(failed), postings=postings, skipped_lines=skipped, notes=notes)

    @staticmethod
    def _cut_label(name: str, line: SourceResultLine) -> str:
        if line.truncation_reason is None:
            return name[:40]
        return f"{name[:40]}: {line.postings_found} read, {line.truncation_reason}"

    @staticmethod
    def _named(labels: list[str]) -> str:
        more = f" and {len(labels) - NAMED_SOURCES} more" if len(labels) > NAMED_SOURCES else ""
        return ", ".join(labels[:NAMED_SOURCES]) + more

    @classmethod
    def _notes(cls, rate_limited: int, cut_short: list[str], not_reached: list[str], new: int) -> tuple[str, ...]:
        notes = []
        if rate_limited:
            notes.append(f"scan: {rate_limited} source(s) rate limited, will retry next run")
        if cut_short:
            notes.append(f"scan: {len(cut_short)} source(s) list more postings than were read ({cls._named(cut_short)})")
        if not_reached:
            notes.append(f"scan: ran out of time or requests before {len(not_reached)} source(s) ({cls._named(not_reached)})")
        if new >= MAX_POSTINGS_PER_SCAN:
            notes.append(f"scan: stopped at {MAX_POSTINGS_PER_SCAN} new postings, the rest is read in the next run")
        return tuple(notes)

    def _land(self, line: ScannerJobLine, labels: dict[int, str], new: int) -> bool | None:
        """True: queued. False: already queued by an earlier scan. None: skipped (over the cap or not a valid posting). Only
        new postings count toward the cap, or the known ones would keep the sources scanned last out for good."""
        if new >= MAX_POSTINGS_PER_SCAN:
            return None
        try:
            return self.sink.add(to_normalized(line, labels.get(line.source_id, "scanner")))
        except (ValidationError, ValueError):
            return None

    def _result(self, line: SourceResultLine) -> str:
        outcome = self.store.record_result(line.source_id, line.status)
        if outcome is not None and outcome.auto_disabled:
            log.warning("source disabled after repeated failures", extra={"source_id": line.source_id, "status": line.status})
        if line.status in NOT_A_FAILURE:
            return "limited"
        return "ok" if line.status in HEALTHY else "failed"

    def _relay(self, line: ScannerNetLine) -> None:
        if self.netlog is None:
            return
        try:
            self.netlog.record("scanner", line.host, line.purpose, line.status, line.bytes)
        except Exception:
            log.exception("network_log relay failed")
