"""IngestService: inbox -> guard -> trust -> filters -> dedup -> postings -> JobsRepo.

Order matters and is the security contract: every posting passes jhp.security.gate.inspect_posting BEFORE
anything is stored, the raw HTML is discarded right after, and the stored description is the cleaned, 12000
character text. Filters and dedup then decide what happens; the job tables are written only through JobsRepo.

Result statuses (contracts IngestResult): `new` (a job was created), `merged` (an existing job under another URL
or board, or a fuzzy title match), `duplicate` (the same URL again, or a user-owned job: nothing changes),
`rejected` (invalid payload or a filter said no; the posting is remembered, no job exists).
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Literal
from urllib.parse import urlsplit

from contracts.models import IngestResult, NormalizedPosting, Profile, parse_inbox_payload
from contracts.ports import Clock, JobsRepo, JobSourceRef, JobUpsert
from pydantic import ValidationError
from sqlalchemy import Engine

from jhp.domain import filters
from jhp.domain.dedup import Candidate, Sighting, find_match, is_repost, requisition_ids, source_host
from jhp.domain.job_key import make_key
from jhp.domain.normalize import city_key, company_key, role_key
from jhp.domain.store import MAX_ATTEMPTS, InboxRow, InboxStore, PostingStore, PostingWrite, SqlJobIndex
from jhp.domain.url_key import canonical_job_key, normalize_url
from jhp.security.gate import inspect_posting

log = logging.getLogger(__name__)

MAX_URL_KEYS = 10
REASON_USER_OWNED = "user_owned"
REASON_SAME_URL = "same_url"
REASON_POSSIBLE_DUPLICATE = "possible_duplicate"
REASON_REPOST = "repost"
ORIGIN_TO_JOB_ORIGIN: dict[str, Literal["match", "url", "alert", "board", "import", "paste", "extension"]] = {
    "scanner": "match", "alerts_rss": "alert", "gmail": "alert", "extension": "extension", "guest_cli": "board",
    "helper": "board", "paste": "paste", "url": "url", "import": "import",
}


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


def posting_url_keys(p: NormalizedPosting) -> list[str]:
    """Every key under which this posting may already be known: canonical, normalised, apply link, ATS identity."""
    keys: list[str] = []
    for url in (p.url, p.apply_url):
        if url:
            keys += [canonical_job_key(url), normalize_url(url)]
    if p.listing_identity:
        li = p.listing_identity
        keys.append(f"{li.ats_provider}:{li.board_slug}:{li.posting_id}".lower())
    return list(dict.fromkeys(_host_scoped(k, p.url) for k in keys if k))[:MAX_URL_KEYS]


def _host_scoped(key: str, url: str) -> str:
    """A `greenhouse:<id>` key from a non-Greenhouse host (the gh_jid parameter is honoured anywhere) is scoped to
    that host, so a hostile page cannot claim a real posting's identity."""
    host = (urlsplit(url).hostname or "").lower()
    if re.fullmatch(r"greenhouse:\d+", key) and not (host == "greenhouse.io" or host.endswith(".greenhouse.io")):
        return f"{host}|{key}"
    return key


class SqlIngestService:
    """Implements contracts.ports.IngestService over SQLite (inbox, postings) and a JobsRepo."""

    def __init__(self, engine: Engine, jobs: JobsRepo, profile: Callable[[], Profile], clock: Clock | None = None,
                 filter_config: Callable[[Profile], filters.FilterConfig] = filters.config_from_profile) -> None:
        self.engine = engine
        self.jobs = jobs
        self._profile = profile
        self.clock = clock or SystemClock()
        self._filter_config = filter_config
        self.inbox = InboxStore(engine)
        self.postings = PostingStore(engine)
        self.index = SqlJobIndex(engine)

    # ------------------------------------------------------------------ public port
    def ingest(self, p: NormalizedPosting) -> IngestResult:
        now = self.clock.now()
        outcome = inspect_posting(p)  # 1. guard first: nothing below sees raw HTML or uncleaned text
        ckey, rkey, city = company_key(p.company), role_key(p.title), city_key(p.location or "")
        keys = posting_url_keys(p)
        primary_key = _host_scoped(canonical_job_key(p.url), p.url) or normalize_url(p.url)
        reqs = requisition_ids(p.requisition_id, outcome.description_text)

        profile = self._profile()
        policy = self.postings.source_location_policy(p.source_id)
        config = self._filter_config(profile)
        if config.problems:
            log.warning("profile filter entries ignored: %s", "; ".join(config.problems))
        verdict = filters.apply_filters(p, config, company_key=ckey, now=now, policy=policy,
                                       description=outcome.description_text)

        flags = list(outcome.trust_flags)
        history = self.postings.history(ckey)
        if is_repost(Sighting(ckey, rkey, p.url, now.date(), source_host(p.url)), history):
            flags.append(REASON_REPOST)
        report = {**outcome.guard_report, "filters": list(verdict.reasons), "visa_signal": verdict.visa_signal,
                  "relocation_signal": verdict.relocation_signal}
        posting_id, _created = self.postings.upsert(PostingWrite(
            source_id=p.source_id, url_key=primary_key, url=p.url, apply_url=p.apply_url, company=p.company,
            company_key=ckey, role=p.title, role_key=rkey, location=p.location, city_key=city, work_mode=p.workplace,
            remote_scope=list(p.remote_scope) if p.remote_scope else None,
            requisition_id=next(iter(sorted(reqs)), None),
            listing_identity=p.listing_identity.model_dump() if p.listing_identity else None, country=p.country,
            salary=p.salary.model_dump(mode="json") if p.salary else None, posted_at=p.posted_at,
            closes_at=p.closes_at, lang=p.language, description_text=outcome.description_text,
            description_hash=outcome.description_hash, trust_score=outcome.trust_score,
            trust_flags=list(dict.fromkeys(flags)), guard_report=report, is_agency=p.is_agency, seen_at=now))

        match = find_match(Candidate(ckey, rkey, p.title, city, keys, reqs), self.index)
        known = match.job
        # A job that already exists is updated with this sighting whatever the filters say today.
        if verdict.passed is False and known is None:
            return IngestResult(status="rejected", job_id=None, reasons=list(verdict.reasons))

        if known is not None and known.user_owned:
            # The user already acted on this job: it is never touched again, not even to record another sighting
            # (a merge would hand company/role/posting of a user-owned job to whatever page matched it).
            return IngestResult(status="duplicate", job_id=known.job_id, reasons=[REASON_USER_OWNED])

        merge_into = known.job_id if known is not None and match.mode in ("exact", "fuzzy") else None
        upsert = JobUpsert(
            merge_into=merge_into, posting_id=posting_id, origin=ORIGIN_TO_JOB_ORIGIN[p.origin], company=p.company,
            company_key=ckey, role=p.title, role_key=rkey, location=p.location, city_key=city or None,
            work_mode=p.workplace, url=p.url, apply_url=p.apply_url,
            listing_key=make_key(p.company, p.title, p.url)[:300], url_keys=keys or [primary_key],
            possible_duplicate_of=known.job_id if known is not None and match.mode in ("fuzzy", "near") else None,
            is_agency=p.is_agency,
            source=JobSourceRef(source_id=p.source_id, label=p.source_label[:80], url=p.url))
        result = self.jobs.create_or_merge(upsert)
        return self._decorate(result, match.mode, known.user_owned if known else False, by_url=match.by_url)

    def process_inbox(self, limit: int) -> list[IngestResult]:
        """Claim up to `limit` pending rows and ingest them; returns the results of the rows finished in this call.

        A row that raises is released for a retry (up to MAX_ATTEMPTS, then recorded as rejected/internal_error), so a
        transient failure never drops a posting for good. Ingest is idempotent, so a retry after a half-done attempt
        (posting stored, job not yet written) finishes the job.
        """
        results: list[IngestResult] = []
        for row in self.inbox.claim(limit, self.clock.now()):
            outcome = self._process_row(row)
            if outcome is not None:
                results.append(outcome)
        return results

    # ------------------------------------------------------------------ internals
    def _process_row(self, row: InboxRow) -> IngestResult | None:
        try:
            posting = parse_inbox_payload(row.payload)
        except (ValidationError, ValueError):
            result = IngestResult(status="rejected", job_id=None, reasons=["invalid_payload"])
        else:
            try:
                result = self.ingest(posting)
            except Exception as exc:  # one bad row must not stop the inbox; log the type, never the content
                attempts = row.attempts  # already counted when the row was claimed
                log.error("ingest failed for inbox row %s (attempt %s): %s", row.id, attempts, type(exc).__name__)
                if attempts < MAX_ATTEMPTS:
                    self.inbox.release(row, attempts, type(exc).__name__)
                    return None
                result = IngestResult(status="rejected", job_id=None, reasons=["internal_error"])
        self.inbox.mark_processed(row, result.model_dump_json(), self.clock.now())
        return result

    @staticmethod
    def _decorate(result: IngestResult, mode: str, user_owned: bool, by_url: bool) -> IngestResult:
        reasons = list(result.reasons)
        status = result.status
        if user_owned:
            status, reasons = "duplicate", [*reasons, REASON_USER_OWNED]
        elif by_url and status != "new":
            status = "duplicate"
            reasons.append(REASON_SAME_URL)
        if mode in ("fuzzy", "near"):
            reasons.append(REASON_POSSIBLE_DUPLICATE)
        return IngestResult(status=status, job_id=result.job_id, reasons=list(dict.fromkeys(reasons))[:20])

