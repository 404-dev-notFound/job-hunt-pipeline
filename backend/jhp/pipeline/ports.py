"""Ports WP6 needs that contracts/ports.py does not define yet (see the WP6 report, "Contract requests").

Everything here is a Protocol plus small frozen dataclasses. Real implementations are bound in jhp/wiring.py
(Wave 2); `jhp.pipeline.reads.SqlPipelineReads` is the read-only SQL adapter used until a repo port exists.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol, runtime_checkable

from contracts.models import NormalizedPosting, ScanSource


@dataclass(frozen=True)
class JobView:
    job_id: str
    status: str
    company: str
    role: str
    location: str | None
    url: str | None
    apply_url: str | None
    score_5: float | None
    fit_summary: str | None
    gaps: str | None
    visa_note: str | None
    cv_flag: str | None
    folder: str | None
    prepared_at: datetime | None


@dataclass(frozen=True)
class ContactView:
    id: int
    name: str | None
    title: str | None
    email: str | None
    linkedin_url: str | None
    email_subject: str | None
    email_body: str | None
    credit_used: int


@dataclass(frozen=True)
class DocView:
    id: int
    kind: str
    path: str
    sha256: str | None


@dataclass(frozen=True)
class DescribeTarget:
    job_id: str
    host: str  # of the posting page; "" when it has none


@dataclass(frozen=True)
class DescribeOutcome:
    status: Literal["described", "unavailable", "scanner_down"]
    reason: str | None = None


@runtime_checkable
class Describer(Protocol):
    """Fetches the text of a posting that was listed without it (jhp.sources.describe implements it)."""

    def describe(self, job_id: str) -> DescribeOutcome: ...

    def adopt_pasted(self) -> int:
        """Use text the user pasted for a job without a description; returns how many jobs got one."""
        ...


@runtime_checkable
class PipelineReads(Protocol):
    """Read-only queries over tables other packages own (jobs, contacts, documents, sources)."""

    def inbox_left(self, untried_only: bool = False) -> int:
        """Inbox rows nobody has finished or holds; with `untried_only` without the ones that failed before."""
        ...

    def jobs_needing_scoring(self, limit: int, now: datetime | None = None) -> list[str]: ...

    def jobs_triage_exhausted(self, limit: int) -> list[str]:
        """`Needs scoring` jobs whose triage failed 3 times (counted attempts), so they are never planned again."""
        ...

    def jobs_evaluation_exhausted(self, limit: int) -> list[str]:
        """`Queued` jobs without an evaluation whose evaluate step failed 3 times: they are never planned again."""
        ...

    def jobs_needing_evaluation(self, limit: int, now: datetime) -> list[str]:
        """Queued jobs that never had a successful evaluate step, minus ones in backoff or past the failure bound."""
        ...

    def jobs_scored_by_older_rules(self, limit: int, now: datetime) -> list[str]:
        """Jobs whose latest evaluation was made under an earlier rubric and is due once more under the current one."""
        ...

    def jobs_needing_description(self, now: datetime) -> list[DescribeTarget]:
        """`Needs scoring` jobs without a usable description whose page is due for a (first or repeated) look, oldest first."""
        ...

    def jobs_scored_without_description(self, limit: int) -> list[str]:
        """Jobs an earlier version evaluated or queued although their posting has no usable description."""
        ...

    def triage_scores(self, job_ids: list[str]) -> dict[str, float]:
        """The latest triage score of each job that has one."""
        ...

    def job_status(self, job_id: str) -> str | None: ...

    def job_view(self, job_id: str) -> JobView | None: ...

    def contacts(self, job_id: str) -> list[ContactView]: ...

    def documents(self, job_id: str) -> list[DocView]: ...

    def scan_sources(self) -> list[ScanSource]: ...


class DailyCallsPort(Protocol):
    def remaining(self) -> int | None:
        """AI requests the provider still accepts today; None when it has no daily count."""
        ...


@dataclass(frozen=True)
class BudgetCheck:
    ok: bool
    reason: str | None = None


@dataclass(frozen=True)
class RunUsage:
    tokens_in: int = 0
    tokens_out: int = 0
    est_cost_usd: float = 0.0


@runtime_checkable
class BudgetPort(Protocol):
    """WP4's spend guard as the pipeline sees it: ask before spending, read the ledger when finishing."""

    def check(self, run_id: int) -> BudgetCheck:
        """ok=False when any per-run, per-day or per-month cap is reached or the AI circuit breaker is open."""
        ...

    def usage(self, run_id: int) -> RunUsage: ...


@dataclass(frozen=True)
class ScanSummary:
    sources_ok: int = 0
    sources_failed: int = 0
    postings: int = 0
    skipped_lines: int = 0
    notes: tuple[str, ...] = ()


@runtime_checkable
class ScanStage(Protocol):
    """The scan step: ask the scanner sidecar, land every job line in `inbox` (WP2's scan_step implements it)."""

    def run(self, run_id: int) -> ScanSummary: ...


RefilterStatus = Literal["unchanged", "no_titles", "busy", "done", "continued", "retry"]


@dataclass(frozen=True)
class RefilterReport:
    """`continued`: the time limit was reached, the next call goes on from there. `retry`: some postings raised an error and
    the pass is repeated by the next call."""

    status: RefilterStatus
    checked: int = 0
    new: int = 0
    merged: int = 0
    rejected: int = 0
    unreadable: int = 0
    failed: int = 0


@runtime_checkable
class Refilter(Protocol):
    def run(self) -> RefilterReport:
        """Apply the current profile filters to stored postings without a job, once per change of the profile."""
        ...


@runtime_checkable
class PostingSink(Protocol):
    """Where the default scan stage lands a scanner job line (WP2/WP9 own the inbox INSERT)."""

    def add(self, posting: NormalizedPosting) -> bool:
        """False when this posting was already queued by an earlier scan."""
        ...


@runtime_checkable
class NetLogSink(Protocol):
    """Relay of scanner `net` lines to network_log (WP1 owns the table)."""

    def record(self, component: str, host: str, purpose: str, status: str, size: int) -> None: ...


@runtime_checkable
class Exporter(Protocol):
    def export(self) -> str | None:
        """Refresh the user-facing export (workbook); returns a short note or None."""
        ...


@runtime_checkable
class LivenessStage(Protocol):
    def sweep(self, run_id: int) -> int:
        """Re-check open postings through the scanner; returns how many were checked."""
        ...
