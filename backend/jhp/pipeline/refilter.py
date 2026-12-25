"""Apply a changed profile to the postings that are already stored.

    docker compose exec worker python -m jhp.pipeline.refilter

The scan skips URLs it knows, so a posting rejected under an old profile never comes back by itself. When a profile field
the filters read has changed, every open posting WITHOUT a job is judged again with the current profile. One that passes now
goes through the matching and merge rules of ingest and becomes a job; one that still fails gets its stored reasons updated.
Database and regular expressions only: no network, no AI.

Jobs are never re-judged: a new exclude word does not remove a job, it only affects postings without one.

Progress lives in the internal `integrations` row `profile_filter`: the fingerprint of the profile applied last, and, while a
pass is unfinished, the posting it got to. A claim in the same row keeps the worker and the command from working at the same time.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from contracts import tables
from contracts.models import NormalizedPosting, Profile
from contracts.ports import Clock
from pydantic import ValidationError
from sqlalchemy import Engine, select

from jhp.domain import filters
from jhp.domain.ingest import SqlIngestService
from jhp.integrations.postings import client_id_for
from jhp.integrations.store import IntegrationsStore
from jhp.pipeline.ports import RefilterReport, RefilterStatus

log = logging.getLogger("jhp.pipeline")
STATE_ROW = "profile_filter"
BATCH = 200
TIME_BUDGET = timedelta(minutes=2)  # about 4,000 postings take a few seconds
COMMAND_TIME_BUDGET = timedelta(hours=1)
CLAIM_TTL = timedelta(minutes=10)  # renewed by every batch; a process that died loses it after this
MAX_PASSES = 3  # a posting that raises every time must not repeat the pass in every run for good
# Everything filters.config_from_profile reads, plus the languages.
FILTER_FIELDS = ("target_titles", "include_keywords", "exclude_keywords", "target_locations", "work_modes", "hard_filters",
                 "excluded_companies", "visa", "languages", "salary_expectation")
QUEUED_ORIGINS = ("extension", "alerts_rss", "gmail", "url", "guest_cli", "helper", "import")
_ROW_TO_POSTING = {"title": "role", "company": "company", "url": "url", "apply_url": "apply_url", "location": "location",
                   "country": "country", "workplace": "work_mode", "posted_at": "posted_at", "closes_at": "closes_at",
                   "requisition_id": "requisition_id", "language": "lang"}


class _Busy(Exception):
    """Another process holds the claim, or took it over."""


def filter_fingerprint(profile: Profile) -> str:
    """Changes exactly when a field the filters read changes; the order of a list does not matter."""
    values = profile.model_dump(mode="json", include=set(FILTER_FIELDS))
    canonical = {name: sorted(value) if isinstance(value, list) else value for name, value in values.items()}
    return hashlib.sha256(json.dumps(canonical, sort_keys=True).encode("utf-8")).hexdigest()


def _json(raw: object) -> Any:
    return json.loads(str(raw)) if raw else None


class StoredPostingRefilter:
    """Implements jhp.pipeline.ports.Refilter."""

    def __init__(self, engine: Engine, ingest: SqlIngestService, profile: Callable[[], Profile], clock: Clock,
                 time_budget: timedelta = TIME_BUDGET) -> None:
        self.engine, self.ingest, self.clock = engine, ingest, clock
        self._profile, self._time_budget = profile, time_budget
        self._state = IntegrationsStore(engine, clock)
        self._policies: dict[int | None, str] = {}

    def run(self) -> RefilterReport:
        profile = self._profile()
        fingerprint = filter_fingerprint(profile)
        config = filters.config_from_profile(profile)
        if not any(title.strip() for title in config.title_positive):
            return RefilterReport("no_titles")  # accepts every title: all stored postings would become jobs at once
        claim = uuid4().hex
        try:
            state = self._state.update_atomic(STATE_ROW, lambda now: self._claimed(now, fingerprint, claim))
            if state.get("applied") == fingerprint:
                return RefilterReport("unchanged")
            return self._work(config, fingerprint, claim, state)
        except _Busy:
            return RefilterReport("busy")
        except Exception:
            self._save(claim, {"claim": None})  # the next call may go on at once
            raise

    # ------------------------------------------------------------------ progress row
    def _claimed(self, state: dict[str, Any], fingerprint: str, claim: str) -> dict[str, Any]:
        if state.get("applied") == fingerprint:
            return state
        now = self.clock.now()
        if state.get("claim") and now - datetime.fromisoformat(state["claimed_at"]) < CLAIM_TTL:
            raise _Busy
        same = state.get("pending") == fingerprint
        return {"applied": state.get("applied"), "pending": fingerprint, "after_id": state.get("after_id", 0) if same else 0,
                "failed": state.get("failed", 0) if same else 0, "passes": state.get("passes", 0) if same else 0,
                "claim": claim, "claimed_at": now.isoformat()}

    def _save(self, claim: str, change: Mapping[str, Any]) -> None:
        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            if state.get("claim") != claim:
                raise _Busy
            return {**state, "claimed_at": self.clock.now().isoformat(), **change}

        self._state.update_atomic(STATE_ROW, mutate)

    # ------------------------------------------------------------------ the pass
    def _work(self, config: filters.FilterConfig, fingerprint: str, claim: str, state: Mapping[str, Any]) -> RefilterReport:
        started, after_id, failed_before = self.clock.now(), int(state["after_id"]), int(state["failed"])
        tally: Counter[str] = Counter()
        while rows := self.ingest.postings.without_job(after_id, BATCH):
            if self.clock.now() - started > self._time_budget:
                self._save(claim, {"claim": None})
                return self._report("continued", tally)
            self._batch(rows, config, tally)
            after_id = int(rows[-1]["id"])
            self._save(claim, {"after_id": after_id, "failed": failed_before + tally["failed"]})
        passes = int(state["passes"]) + 1
        if failed_before + tally["failed"] and passes < MAX_PASSES:
            self._save(claim, {"claim": None, "after_id": 0, "failed": 0, "passes": passes})
            return self._report("retry", tally)
        self._save(claim, {"applied": fingerprint, "pending": None, "after_id": 0, "failed": 0, "passes": 0, "claim": None})
        return self._report("done", tally)

    @staticmethod
    def _report(status: RefilterStatus, tally: Counter[str]) -> RefilterReport:
        return RefilterReport(status, **{name: tally[name] for name in ("checked", "new", "merged", "rejected", "unreadable", "failed")})

    def _batch(self, rows: Sequence[Mapping[str, Any]], config: filters.FilterConfig, tally: Counter[str]) -> None:
        """Judge the whole batch, store what changed in one transaction, then file the postings that pass."""
        changed: dict[int, dict[str, object]] = {}
        passing: list[tuple[int, NormalizedPosting, filters.FilterResult]] = []
        for row in rows:
            tally["checked"] += 1
            try:
                posting = self._posting(row)
            except (ValidationError, ValueError):  # stored before a rule of today's contract
                tally["unreadable"] += 1
                continue
            verdict = self.ingest.judge_stored(posting, config, self._policy(posting.source_id))
            said = {"filters": list(verdict.reasons), "visa_signal": verdict.visa_signal, "relocation_signal": verdict.relocation_signal}
            stored = self.ingest.postings.report(row)
            if any(stored.get(key) != value for key, value in said.items()):
                changed[int(row["id"])] = said
            if verdict.passed:
                passing.append((int(row["id"]), posting, verdict))
            else:
                tally["rejected"] += 1
        if changed:
            self.ingest.postings.record_verdicts(changed)
        for posting_id, posting, verdict in passing:
            self._file(posting_id, posting, verdict, tally)

    def _file(self, posting_id: int, posting: NormalizedPosting, verdict: filters.FilterResult, tally: Counter[str]) -> None:
        try:
            origin, label = self._provenance(posting)
            result = self.ingest.file_stored(posting.model_copy(update={"origin": origin, "source_label": label}), posting_id, verdict)
        except Exception as exc:  # one bad posting must not stop the others; log the type, never the content
            log.error("refilter failed for posting %s: %s", posting_id, type(exc).__name__)
            tally["failed"] += 1
            return
        tally[result.status] += 1

    def _policy(self, source_id: int | None) -> str:
        if source_id not in self._policies:
            self._policies[source_id] = self.ingest.postings.source_location_policy(source_id)
        return self._policies[source_id]

    @staticmethod
    def _posting(row: Mapping[str, Any]) -> NormalizedPosting:
        return NormalizedPosting(
            origin="scanner", source_id=row["source_id"], source_label="", trust=None, description_text=row["description_text"] or "",
            remote_scope=_json(row["remote_scope"]), listing_identity=_json(row["listing_identity"]), salary=_json(row["salary"]),
            is_agency=bool(row["is_agency"]), **{name: row[column] for name, column in _ROW_TO_POSTING.items()})

    def _provenance(self, p: NormalizedPosting) -> tuple[str, str]:
        """(origin, source label) for the job. The posting row has neither: scanned postings have a source, the others are
        found through their inbox row. A pasted text has an inbox id that does not follow from the URL, so it is what remains."""
        with self.engine.connect() as conn:
            if p.source_id is not None:
                src = tables.sources
                return "scanner", conn.execute(select(src.c.provider).where(src.c.id == p.source_id)).scalar() or "scanner"
            box = tables.inbox
            ids = [client_id_for(origin, p.url) for origin in QUEUED_ORIGINS]
            found = conn.execute(select(box.c.origin, box.c.payload).where(box.c.client_id.in_(ids)).order_by(box.c.id)).first()
        if found is None:
            return "paste", "paste"
        return found.origin, str(_json(found.payload).get("source_label") or found.origin)


_EXPLAIN: dict[str, str] = {
    "unchanged": "Nothing to do: the current profile was already applied to the stored postings.",
    "no_titles": "Nothing done: the profile has no target titles or include keywords, so every stored posting would become a job.",
    "busy": "Nothing done: the worker is applying the profile right now.",
    "done": "The current profile is applied to the stored postings.",
    "continued": "Time limit reached: run the command again to go on.",
    "retry": "Some postings failed: they are tried again in the next run, or when you run the command again.",
}


def _wire() -> StoredPostingRefilter:
    from jhp.db.engine import create_db_engine, database_path
    from jhp.db.jobs_repo import SqlJobsRepo
    from jhp.onboarding.store import SqlProfileRepo
    from jhp.pipeline.clock import SystemClock

    engine, clock = create_db_engine(database_path()), SystemClock()
    profile = SqlProfileRepo(engine).get
    return StoredPostingRefilter(engine, SqlIngestService(engine, SqlJobsRepo(engine), profile, clock), profile, clock, COMMAND_TIME_BUDGET)


def main(argv: Sequence[str] | None = None, wire: Callable[[], StoredPostingRefilter] = _wire) -> int:
    argparse.ArgumentParser(prog="python -m jhp.pipeline.refilter",
                            description="Apply the current profile to stored postings that have no job.").parse_args(argv)
    report = wire().run()
    print(_EXPLAIN[report.status])
    if report.status in ("done", "continued", "retry"):
        print(f"refiltered {report.checked}, new {report.new}, merged {report.merged}, still rejected {report.rejected}, "
              f"unreadable {report.unreadable}, failed {report.failed}")
    return 0 if report.status in ("unchanged", "no_titles", "done") else 1


if __name__ == "__main__":
    raise SystemExit(main())
