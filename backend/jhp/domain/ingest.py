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
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

from contracts.models import IngestResult, NormalizedPosting, Profile, parse_inbox_payload
from contracts.ports import Clock, JobsRepo, JobSourceRef, JobUpsert
from pydantic import ValidationError
from sqlalchemy import Engine

from jhp.domain import filters
from jhp.domain.dedup import Candidate, Sighting, find_match, is_repost, requisition_ids, source_host
from jhp.domain.description import NO_DESCRIPTION_FOUND, has_description
from jhp.domain.job_key import make_key
from jhp.domain.normalize import city_key, company_key, role_key
from jhp.domain.store import MAX_ATTEMPTS, SKIPPED_VISA, InboxRow, InboxStore, PostingStore, PostingWrite, SqlJobIndex
from jhp.domain.url_key import canonical_job_key, normalize_url
from jhp.security.gate import inspect_posting

log = logging.getLogger(__name__)

MAX_URL_KEYS = 10
REASON_USER_OWNED = "user_owned"
REASON_SAME_URL = "same_url"
REASON_POSSIBLE_DUPLICATE = "possible_duplicate"
REASON_REPOST = "repost"
REASON_CSS_OVER_LIMIT = "css_over_limit"
ORIGIN_TO_JOB_ORIGIN: dict[str, Literal["match", "url", "alert", "board", "import", "paste", "extension"]] = {
    "scanner": "match", "alerts_rss": "alert", "gmail": "alert", "extension": "extension", "guest_cli": "board",
    "helper": "board", "paste": "paste", "url": "url", "import": "import",
}


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


def _identity(url: str | None) -> str:
    """The page's canonical identity (same posting however it is linked); '' when there is none or the URL is bad.
    Hosts are not enough: every employer on LinkedIn, Indeed, Greenhouse or Lever shares one host."""
    try:
        return canonical_job_key(url) if url else ""
    except ValueError:
        return ""


def _page_keys(url: str) -> list[str]:
    return [canonical_job_key(url), normalize_url(url)]


def _is_own_apply_page(page_url: str, apply_url: str) -> bool:
    """The apply link is this posting's own page: the same canonical posting, or a page below it (`/jobs/9/apply`).
    Compared by canonical key, never by host: every employer on Lever, Greenhouse, LinkedIn or Indeed shares one host,
    and a key made of a job site's own posting id has no pages below it."""
    page, apply = _identity(page_url), _identity(apply_url)
    return bool(page) and (apply == page or apply.startswith(page + "/"))


def posting_url_keys(p: NormalizedPosting) -> tuple[list[str], list[str]]:
    """(own keys, claim keys).

    Own keys are the ones this posting's page and listing identity vouch for: they are matched against known jobs and
    recorded for the job. The keys of an apply link to any page but the posting's own are only a claim made by this page
    (a hostile page can link to any real posting): they are returned separately, may match an existing job only when
    the company agrees (see dedup.find_match), and are never recorded as the job's own key. The apply link itself stays
    in JobUpsert.apply_url as a plain field."""
    own: list[str] = _page_keys(p.url)
    claims: list[str] = []
    if p.apply_url:
        (own if _is_own_apply_page(p.url, p.apply_url) else claims).extend(_page_keys(p.apply_url))
    if p.listing_identity:
        li = p.listing_identity
        own.append(f"{li.ats_provider}:{li.board_slug}:{li.posting_id}".lower())
    keep_own = list(dict.fromkeys(k for k in own if k))[:MAX_URL_KEYS]
    return keep_own, [k for k in dict.fromkeys(claims) if k and k not in keep_own][:MAX_URL_KEYS]


@dataclass(frozen=True)
class _PostingIdentity:
    """What matching needs to know about one posting (see posting_url_keys for own and claim keys)."""

    company_key: str
    role_key: str
    city_key: str
    primary_key: str
    keys: list[str]
    claim_keys: list[str]
    requisitions: frozenset[str]


def _identify(p: NormalizedPosting, requisitions: frozenset[str]) -> _PostingIdentity:
    keys, claim_keys = posting_url_keys(p)
    return _PostingIdentity(company_key(p.company), role_key(p.title), city_key(p.location or ""),
                            canonical_job_key(p.url) or normalize_url(p.url), keys, claim_keys, requisitions)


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
        p = self._as_known_page(p)
        outcome = inspect_posting(p)  # 1. guard first: nothing below sees raw HTML or uncleaned text
        if outcome.css_over_limit:  # hidden and visible text cannot be told apart: skipped, nothing is stored
            log.warning("posting skipped (%s): its style sheets are too large to check (origin %s, source %s)",
                        REASON_CSS_OVER_LIMIT, p.origin, p.source_id)
            return IngestResult(status="rejected", job_id=None, reasons=[REASON_CSS_OVER_LIMIT])
        primary_key = canonical_job_key(p.url) or normalize_url(p.url)
        if not primary_key:
            # No key can be derived from the page URL (`https://x..example/j`, port 99999, an over-long label): every
            # such URL would share the empty key and merge unrelated postings, so the posting is refused. The URL
            # contract rejects these shapes; this guard covers rows stored before it and anything built around it.
            return IngestResult(status="rejected", job_id=None, reasons=["invalid_url"])
        if p.apply_url and not (canonical_job_key(p.apply_url) or normalize_url(p.apply_url)):
            p = p.model_copy(update={"apply_url": None})  # an apply link no key can be derived from is dropped, not stored
        who = _identify(p, requisition_ids(p.requisition_id, outcome.description_text))

        profile = self._profile()
        policy = self.postings.source_location_policy(p.source_id)
        config = self._filter_config(profile)
        if config.problems:
            log.warning("profile filter entries ignored: %s", "; ".join(config.problems))
        verdict = filters.apply_filters(p, config, company_key=who.company_key, now=now, policy=policy,
                                       description=outcome.description_text)

        flags = list(outcome.trust_flags)
        history = self.postings.history(who.company_key)
        if is_repost(Sighting(who.company_key, who.role_key, p.url, now.date(), source_host(p.url)), history):
            flags.append(REASON_REPOST)
        report = {**outcome.guard_report, "filters": list(verdict.reasons), "visa_signal": verdict.visa_signal,
                  "relocation_signal": verdict.relocation_signal}
        posting_id, _created = self.postings.upsert(PostingWrite(
            source_id=p.source_id, url_key=primary_key, url=p.url, apply_url=p.apply_url, company=p.company,
            company_key=who.company_key, role=p.title, role_key=who.role_key, location=p.location, city_key=who.city_key, work_mode=p.workplace,
            remote_scope=list(p.remote_scope) if p.remote_scope else None,
            requisition_id=next(iter(sorted(who.requisitions)), None),
            listing_identity=p.listing_identity.model_dump() if p.listing_identity else None, country=p.country,
            salary=p.salary.model_dump(mode="json") if p.salary else None, posted_at=p.posted_at,
            closes_at=p.closes_at, lang=p.language, description_text=outcome.description_text,
            description_hash=outcome.description_hash, trust_score=outcome.trust_score,
            trust_flags=list(dict.fromkeys(flags)), guard_report=report, is_agency=p.is_agency, seen_at=now))

        return self._file(p, posting_id, who, verdict)

    def judge_stored(self, p: NormalizedPosting, config: filters.FilterConfig, policy: str) -> filters.FilterResult:
        """Today's filters on a posting that is already stored (`p` is built from its row, so its text is the cleaned one)."""
        return filters.apply_filters(p, config, company_key=company_key(p.company), now=self.clock.now(), policy=policy)

    def file_stored(self, p: NormalizedPosting, posting_id: int, verdict: filters.FilterResult) -> IngestResult:
        """The last part of ingest (matching, merge rules, user-owned rule, job) for a stored posting that passes now. The
        posting row is not touched: this is not a new sighting."""
        # The row keeps one form of an id read from the text; the text gives all of them back.
        from_text = requisition_ids(None, p.description_text)
        known = from_text if p.requisition_id in from_text else requisition_ids(p.requisition_id)
        return self._file(p, posting_id, _identify(p, known), verdict)

    def _file(self, p: NormalizedPosting, posting_id: int, who: _PostingIdentity, verdict: filters.FilterResult) -> IngestResult:
        """Match the posting with the known jobs, then create a job, merge into one, or leave everything as it is."""
        match = find_match(Candidate(who.company_key, who.role_key, p.title, who.city_key, who.keys, who.requisitions, p.url,
                                     who.claim_keys), self.index)
        known = match.job
        # A job that already exists is updated with this sighting whatever the filters say today.
        if verdict.passed is False and (known is None or match.outranked):
            return IngestResult(status="rejected", job_id=None, reasons=list(verdict.reasons))

        blocked = known is not None and known.user_owned and not match.outranked
        if known is not None and blocked:
            # The user already acted on this job: it is never touched again, not even to record another sighting
            # (a merge would hand company/role/posting of a user-owned job to whatever page matched it).
            return IngestResult(status="duplicate", job_id=known.job_id, reasons=[REASON_USER_OWNED])

        merge_into = known.job_id if known is not None and match.mode in ("exact", "fuzzy") else None
        job_identity = _identity(known.url) if known is not None else ""
        owns = bool(job_identity) and _identity(p.url) == job_identity  # the same posting, not just the same host
        # A merge may only add a source row and this page's own URL key. Links and data come from a page that IS the
        # job's own posting; any other page that merely names the same company (even on the same shared board) cannot
        # redirect the apply link or write the location. The exception is an apply link that points at the job's own
        # posting (an aggregator listing linking the employer's real page).
        apply_url, location, work_mode, city = p.apply_url, p.location, p.workplace, who.city_key or None
        if merge_into is not None and not owns:
            if not (p.apply_url and job_identity and _identity(p.apply_url) == job_identity):
                apply_url = None
            location, work_mode, city = None, None, None
        upsert = JobUpsert(
            merge_into=merge_into, posting_id=posting_id, origin=ORIGIN_TO_JOB_ORIGIN[p.origin], company=p.company,
            company_key=who.company_key, role=p.title, role_key=who.role_key, location=location, city_key=city,
            work_mode=work_mode, url=p.url, apply_url=apply_url,
            listing_key=make_key(p.company, p.title, p.url)[:300], url_keys=who.keys or [who.primary_key],
            possible_duplicate_of=known.job_id if known is not None and match.mode in ("fuzzy", "near") else None,
            is_agency=p.is_agency,
            source=JobSourceRef(source_id=p.source_id, label=p.source_label[:80], url=p.url))
        result = self.jobs.create_or_merge(upsert)
        return self._decorate(result, match.mode, blocked, by_url=match.by_url)

    def _as_known_page(self, p: NormalizedPosting) -> NormalizedPosting:
        """Text the user pastes for a posting we already list describes THAT posting: the title and employer guessed from the
        pasted lines are replaced by the stored ones, so a first line like 'About the job' cannot fail the title filter."""
        if p.origin != "paste":
            return p
        row = self.postings.find_page(canonical_job_key(p.url) or normalize_url(p.url), p.url)
        if row is None:
            return p
        return p.model_copy(update={"title": row["role"] or p.title, "company": row["company"] or p.company,
                                    "location": p.location or row["location"], "country": row["country"], "workplace": row["work_mode"]})

    def attach_description(self, posting_id: int, text: str, html: str | None) -> str | None:
        """Give a posting that has no description the text of its own page. Same guard as at ingest (raw HTML is dropped
        after it). Returns None when the posting now has a description, else the reason code."""
        row = self.postings.get(posting_id)
        if row is None:
            return "unknown_posting"
        if has_description(row["description_text"]):
            return None
        posting = NormalizedPosting(
            origin="scanner", source_id=row["source_id"], source_label="description", title=row["role"], company=row["company"],
            url=row["url"], apply_url=row["apply_url"], location=row["location"], country=row["country"], workplace=row["work_mode"],
            posted_at=None, closes_at=None, listing_identity=None, salary=None, trust=None, description_text=text, description_html_raw=html)
        outcome = inspect_posting(posting)
        if outcome.css_over_limit:
            return REASON_CSS_OVER_LIMIT
        if not has_description(outcome.description_text):
            return NO_DESCRIPTION_FOUND
        verdict = filters.apply_filters(posting, self._filter_config(self._profile()), company_key=row["company_key"] or "",
                                       now=self.clock.now(), description=outcome.description_text)
        # Title, place and age were judged when the job was created; only what the text itself says is new.
        stored = [f for f in self.postings.report(row).get("filters") or [] if f != SKIPPED_VISA]
        self.postings.attach_description(posting_id, outcome, {
            "filters": [*stored, *(f for f in verdict.reasons if f == SKIPPED_VISA)],
            "visa_signal": verdict.visa_signal, "relocation_signal": verdict.relocation_signal})
        return None

    def process_inbox(self, limit: int) -> list[IngestResult]:
        """Work through up to `limit` pending rows, ONE at a time: claim a row, count its attempt, ingest it. Returns the
        results of the rows finished in this call.

        A row that raises is released for a retry (up to MAX_ATTEMPTS, then recorded as rejected/internal_error), so a
        transient failure never drops a posting for good. Rows waiting behind a failing or crashing one are not touched
        and lose nothing. Ingest is idempotent, so a retry after a half-done attempt finishes the job.
        """
        results: list[IngestResult] = []
        for row_id in self.inbox.pending_ids(limit, self.clock.now()):
            for row in self.inbox.claim(1, self.clock.now(), only=(row_id,)):  # none when another consumer was faster
                outcome = self._process_row(row)
                if outcome is not None:
                    results.append(outcome)
        return results

    # ------------------------------------------------------------------ internals
    def _process_row(self, row: InboxRow) -> IngestResult | None:
        attempts = self.inbox.start_attempt(row, self.clock.now())
        if attempts is None:  # all attempts used (a crashing or failing row): finished as rejected
            return IngestResult(status="rejected", job_id=None, reasons=["internal_error"])
        try:
            posting = parse_inbox_payload(row.payload)
        except (ValidationError, ValueError):
            result = IngestResult(status="rejected", job_id=None, reasons=["invalid_payload"])
        else:
            try:
                result = self.ingest(posting)
            except Exception as exc:  # one bad row must not stop the inbox; log the type, never the content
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

