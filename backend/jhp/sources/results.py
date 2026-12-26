"""`scan_source_results` (WP2 owns it): what each source returned in each scan, for the Activity page.

One row per source and scan cycle, written as soon as the source answers, so a running scan shows its progress. Rows hold
the source's name, counts, timing and short codes only: no posting text, no URL. The newest KEEP_CYCLES scans are kept (a
run makes one scan, or one more each time it is resumed).
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import Engine, delete, func, insert, select

from contracts import tables
from contracts.models import SourceResultLine
from jhp.db.engine import write_transaction
from jhp.pipeline.clock import to_iso

log = logging.getLogger("jhp.sources")
KEEP_CYCLES = 50
NOT_REACHED = "not_reached"
TRUNCATED_STATUS = "partial"
MAX_NAME = 200
R = tables.scan_source_results


@dataclass(frozen=True)
class ScannedSource:
    """The source as it was when the scan was asked for (its name is copied into the history)."""

    source_id: int
    name: str
    provider: str


def _name_of(source: ScannedSource):
    """The name in the user's list; a custom source's scan entry has none, so the entry is only the fallback."""
    listed = select(func.nullif(func.substr(tables.sources.c.name, 1, MAX_NAME), "")).where(tables.sources.c.id == source.source_id)
    return func.coalesce(listed.scalar_subquery(), source.name[:MAX_NAME])


class ScanResultsStore:
    def __init__(self, engine: Engine, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._engine = engine
        self._now = now

    def record(self, cycle_id: int, run_id: int, source: ScannedSource, line: SourceResultLine, new: int) -> None:
        self._insert(cycle_id, run_id, source, status=line.status, postings_found=max(line.postings_found, line.count),
                     postings_recent=line.count, postings_new=new,
                     pages_read=line.pages_read, truncated=int(line.truncated or line.status == TRUNCATED_STATUS),
                     truncation_reason=line.truncation_reason, error_code=line.error_code,
                     http_status=line.http_status, duration_ms=line.elapsed_ms)

    def record_not_reached(self, cycle_id: int, run_id: int, sources: list[ScannedSource]) -> None:
        """Sources that were asked for but had not answered when the scan ended (the scanner stopped or was unreachable)."""
        for source in sources:
            self._insert(cycle_id, run_id, source, status=NOT_REACHED)

    def _insert(self, cycle_id: int, run_id: int, source: ScannedSource, **values: object) -> None:
        """This history is for display: a write that fails is logged and never costs the scan its postings."""
        try:
            with write_transaction(self._engine) as conn:
                conn.execute(insert(R).values(
                    scan_cycle_id=cycle_id, run_id=run_id, source_id=source.source_id, source_name=_name_of(source),
                    provider=source.provider, at=to_iso(self._now()), **values))
        except Exception:
            log.exception("scan result was not recorded", extra={"source_id": source.source_id})

    def prune(self, keep: int = KEEP_CYCLES) -> int:
        cycles = tables.scan_cycles
        newest = select(cycles.c.id).order_by(cycles.c.id.desc()).limit(keep)
        with write_transaction(self._engine) as conn:
            return conn.execute(delete(R).where(R.c.scan_cycle_id.not_in(newest))).rowcount
