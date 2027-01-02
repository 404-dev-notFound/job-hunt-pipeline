"""The pipeline's scan step (WP2 owns it, WP11 wires it): ask the scanner, land postings in `inbox`, keep source health.

Implements `jhp.pipeline.ports.ScanStage`. For one run it sends the enabled sources to the scanner sidecar and reads
the NDJSON stream:
  * `job` lines become NormalizedPostings written to `inbox` through the PostingSink (idempotent per URL); a line that
    does not validate is counted and skipped, one bad posting never stops the scan;
  * `net` lines are relayed to `network_log` (host only) through the NetLogSink;
  * `source_result` lines update the source's health (`jhp.sources.health`: 429 is not a failure, a passing problem is
    retried later, only a permanent one switches the source off). Failures are held back until the scan is over: when many
    sources failed together it was our own connection, and none is counted. A source the scan never got to is left alone.
    Only the first result of a source that was in the request counts: the scanner handles hostile pages, so it must not be
    able to switch off other sources;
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
from jhp.pipeline.scan_stage import DEFAULT_LOOKBACK_DAYS, MAX_POSTINGS_PER_SCAN, to_normalized
from jhp.sources.health import NOT_A_FAILURE, is_failure, is_outage
from jhp.sources.results import ScannedSource, ScanResultsStore
from jhp.sources.store import SourcesStore

log = logging.getLogger("jhp.sources")
MAX_SOURCES_PER_SCAN = 1000
NAMED_SOURCES = 4
SCAN_BUDGET_S = 1200  # whole boards at one request per second and host: long enough for every seeded source
NOT_REACHED = frozenset({"run-budget", "host-budget"})  # the scan ran out before the source: nothing is known about it


class SourceScanStage:
    def __init__(self, scanner: ScannerClient, store: SourcesStore, sink: PostingSink, netlog: NetLogSink | None = None,
                 budget_s: int = SCAN_BUDGET_S, since_days: int = DEFAULT_LOOKBACK_DAYS, prepare: Callable[[], object] | None = None,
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
        failures: list[SourceResultLine] = []
        cut_short: list[SourceResultLine] = []
        not_reached: list[int] = []
        health_notes: tuple[str, ...] = ()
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
                    if self.results is not None:
                        self.results.record(cycle, run_id, scanned[line.source_id], line, new_from[line.source_id])
                    if line.status == "partial" or line.truncated:
                        cut_short.append(line)
                    if is_failure(line.status):
                        failures.append(line)
                        continue
                    if line.truncation_reason == "rate-limited":
                        self.store.record_result(line.source_id, line.status, line.count, rate_limited=True)
                    else:
                        self.store.record_result(line.source_id, line.status, line.count)
                    ok, rate_limited = ok + (line.status not in NOT_A_FAILURE), rate_limited + (line.status in NOT_A_FAILURE)
        finally:
            health_notes = self._record_failures(failures, ok + rate_limited)
            failed = [{"source_id": str(line.source_id), "status": line.status} for line in failures]
            self.store.finish_cycle(cycle, ok + rate_limited, failed, new)
            if self.results is not None:
                self.results.record_not_reached(cycle, run_id, [scanned[source_id] for source_id in sorted(awaited.union(not_reached))])
                self.results.prune()
        notes = health_notes + self._notes(rate_limited, [self._cut_label(names[line.source_id], line) for line in cut_short],
                                           [names[source_id][:40] for source_id in not_reached], new)
        return ScanSummary(sources_ok=ok + rate_limited, sources_failed=len(failures), postings=postings, skipped_lines=skipped, notes=notes)

    def _record_failures(self, failures: list[SourceResultLine], answered: int) -> tuple[str, ...]:
        """Apply the failures of a finished scan to the sources, unless they were ours. Returns what to say about it."""
        outage = is_outage(["reachable"] * answered + [line.status for line in failures])
        switched_off = 0
        for line in failures:
            if line.status == "network" and line.error_code == "robots_disallow":
                outcome = self.store.record_result(line.source_id, line.status, counted=not outage, robots_unreadable=True)
            else:
                outcome = self.store.record_result(line.source_id, line.status, counted=not outage)
            if outcome is not None and outcome.auto_disabled:
                switched_off += 1
                log.warning("source disabled after repeated failures", extra={"source_id": line.source_id, "status": line.status})
        notes = []
        if outage:
            notes.append(f"scan: {len(failures)} source(s) failed together, which looks like a problem with the internet connection here; "
                         "not counted against them")
        if switched_off:
            notes.append(f"scan: {switched_off} source(s) switched off after repeated failures (see Sources for the reason)")
        return tuple(notes)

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

    def _relay(self, line: ScannerNetLine) -> None:
        if self.netlog is None:
            return
        try:
            self.netlog.record("scanner", line.host, line.purpose, line.status, line.bytes)
        except Exception:
            log.exception("network_log relay failed")
