"""Duplicate detection: which existing job (if any) is this posting, and is it a repost?

Matching ladder (from the legacy Store._match, with the upstream's requisition rule on top):

1. url keys   any canonical/normalised URL key already recorded for a job -> the same job (exact)
2. identity   same company_key and same city (or either city unknown), then
                 - same role_key                         -> exact
                 - same role tokens, plural-insensitive  -> fuzzy (merge, flagged possible duplicate)
                 - same level words and title similarity >= FUZZY_TITLE_MIN -> near (new row, flagged)
   Among several candidates the job whose own page best supports the company name is tried first. A job from a page
   nobody vouches for never absorbs a posting from the employer's own page (see jhp.domain.employer): the company name
   on such a page is only a claim, so the employer's posting gets its own row, flagged as a possible duplicate, even
   when the user skipped the other one. A job the user applied to still matches: a second application is worse.
   Two postings that carry different requisition ids are sibling openings, never one job: the candidate is
   skipped (upstream isDistinctRequisition).

Repost detection (upstream detect-reposts.mjs): the same company + title identity, same source host, on two
or more different URLs, first seen on 2+ distinct dates within the window and spanning at least one day.
Concurrent openings (everything first seen on one sweep date) are not reposts.

Derived in part from the upstream scanner project (c) Santiago Fernandez de Valderrama, MIT (scan.mjs dedup functions and
detect-reposts.mjs at f71ce045).
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, Protocol
from urllib.parse import urlsplit

from contracts.models import FUZZY_TITLE_MIN, USER_OWNED

from jhp.domain.employer import EMPLOYER, UNKNOWN, page_rank
from jhp.domain.normalize import title_similarity
from jhp.domain.url_key import parse_url

LEVEL_TOKENS = frozenset({"i", "ii", "iii", "iv", "v", "1", "2", "3", "4", "senior", "staff", "lead", "principal",
                          "junior", "head", "manager", "director", "intern", "associate"})
MatchMode = Literal["exact", "fuzzy", "near", "none"]

REPOST_WINDOW_DAYS = 90
REPOST_MIN_SPAN_DAYS = 1

_REQ_LABELLED = re.compile(
    r"(?:\b(?:requisition|req)\.?\s*(?:id|no\.?|number|#)?|\bjob\s*(?:id|no\.?|number)|\bref(?:erence)?\.?\s*"
    r"(?:id|no\.?|number|#)?)\s*[:#]?\s*([A-Za-z]{0,4}[-_]?\d[A-Za-z0-9_-]{2,})",
    re.I,
)
_REQ_PREFIXED = re.compile(r"\b((?:JR|R)[-_]?\d{4,})\b")
_WORKDAY_REPOST_SUFFIX = re.compile(r"-\d+$")


@dataclass(frozen=True)
class KnownJob:
    """What matching needs to know about an existing job (read from jobs + its posting)."""

    job_id: str
    status: str
    company_key: str
    role_key: str
    role: str
    city_key: str
    requisition_ids: frozenset[str] = frozenset()
    url: str = ""  # the job's own page (the link its owner vouches for); a merge may only fill links from a page on this host

    @property
    def user_owned(self) -> bool:
        return self.status in USER_OWNED


@dataclass(frozen=True)
class Candidate:
    company_key: str
    role_key: str
    role: str
    city_key: str
    url_keys: Sequence[str]  # keys the posting's OWN page and listing identity vouch for
    requisition_ids: frozenset[str] = frozenset()
    url: str = ""  # the posting's own page: how far it supports the company name
    claim_keys: Sequence[str] = ()  # keys of an apply link to another page: a claim, not an identity


@dataclass(frozen=True)
class Match:
    job: KnownJob | None
    mode: MatchMode
    by_url: bool = False  # matched through a recorded URL key (the same link seen again)
    outranked: bool = False  # the posting is the employer's own, the job comes from a page nobody vouches for


class JobIndex(Protocol):
    """Read side used by matching; implemented over the jobs tables (jhp.domain.store) or in memory."""

    def find_by_url_keys(self, keys: Sequence[str]) -> KnownJob | None: ...

    def jobs_for_company(self, company_key: str) -> list[KnownJob]: ...


def requisition_ids(requisition_id: str | None, text: str = "") -> frozenset[str]:
    """Upper-cased requisition id forms. A supplied id wins; text extraction needs a labelled id with a digit
    and ignores purely numeric ones (too ambiguous). A Workday '-<n>' repost suffix yields both forms."""
    supplied = (requisition_id or "").strip()
    if supplied:
        return frozenset({supplied.upper()})
    folded = " ".join((text or "").split())  # the pattern is cubic on a run of spaces: 800 of them took 4 s
    match = _REQ_LABELLED.search(folded) or _REQ_PREFIXED.search(folded)
    if not match:
        return frozenset()
    raw = match.group(1).upper()
    if re.fullmatch(r"[\d-]+", raw) or not re.search(r"\d", raw):
        return frozenset()
    forms = {raw}
    stripped = _WORKDAY_REPOST_SUFFIX.sub("", raw)
    if stripped != raw and re.search(r"\d", stripped):
        forms.add(stripped)
    return frozenset(forms)


def is_distinct_requisition(known: frozenset[str], candidate: frozenset[str]) -> bool:
    """True when both sides name requisitions and share none: two different openings."""
    return bool(known) and bool(candidate) and known.isdisjoint(candidate)


def singular_tokens(role_key: str) -> frozenset[str]:
    return frozenset(t[:-1] if len(t) > 3 and t.endswith("s") else t for t in role_key.split())


def _same_city(job: KnownJob, city_key: str) -> bool:
    return job.city_key == city_key or not city_key or not job.city_key


def _outranks(posting_rank: int, job: KnownJob) -> bool:
    if posting_rank != EMPLOYER or parse_url(job.url) is None:  # a job without a page (an imported row) made no false claim
        return False
    acted_on = job.user_owned and job.status != "Skipped"
    return page_rank(job.url, job.company_key) == UNKNOWN and not acted_on


def find_match(candidate: Candidate, index: JobIndex) -> Match:
    by_url = index.find_by_url_keys(list(candidate.url_keys))
    if by_url is not None:
        return Match(by_url, "exact", by_url=True)
    # An apply link pointing at another page is only what this page claims. It counts when the company agrees (an
    # aggregator listing that links to the employer's own posting); a different company's page cannot take the job over.
    if candidate.claim_keys:
        claimed = index.find_by_url_keys(list(candidate.claim_keys))
        if claimed is not None and claimed.company_key == candidate.company_key:
            return Match(claimed, "exact", by_url=True)
    match = _match_identity(candidate, index)
    if match.job is not None and _outranks(page_rank(candidate.url, candidate.company_key), match.job):
        return Match(match.job, "near", outranked=True)
    return match


def _match_identity(candidate: Candidate, index: JobIndex) -> Match:
    jobs = [
        j for j in index.jobs_for_company(candidate.company_key)
        if _same_city(j, candidate.city_key) and not is_distinct_requisition(j.requisition_ids, candidate.requisition_ids)
    ]
    jobs.sort(key=lambda j: page_rank(j.url, j.company_key), reverse=True)  # stable: the oldest first among equals
    for job in jobs:
        if job.role_key == candidate.role_key:
            return Match(job, "exact")
    tokens = singular_tokens(candidate.role_key)
    for job in jobs:
        if singular_tokens(job.role_key) == tokens:
            return Match(job, "fuzzy")
    levels = tokens & LEVEL_TOKENS
    for job in jobs:
        if (singular_tokens(job.role_key) & LEVEL_TOKENS) == levels and title_similarity(job.role, candidate.role) >= FUZZY_TITLE_MIN:
            return Match(job, "near")
    return Match(None, "none")


# --------------------------------------------------------------------------- repost detection

@dataclass(frozen=True)
class Sighting:
    """One stored posting, as the repost rule needs it."""

    company_key: str
    role_key: str
    url: str
    first_seen: date
    source_host: str = ""


def source_host(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def title_identity(role_key: str) -> frozenset[str]:
    """The SET of title words: tolerates word-order and punctuation churn, never merges titles that differ by a
    city, language, segment or seniority word."""
    return frozenset(role_key.split())


def to_date(value: datetime | date | str | None) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def is_repost(candidate: Sighting, history: Iterable[Sighting], window_days: int = REPOST_WINDOW_DAYS,
              min_span_days: int = REPOST_MIN_SPAN_DAYS) -> bool:
    """Would adding `candidate` to `history` make a repost cluster (same opening re-listed under a new URL)?"""
    identity = title_identity(candidate.role_key)
    cluster = [
        s for s in history
        if s.company_key == candidate.company_key
        and title_identity(s.role_key) == identity
        and s.source_host == candidate.source_host
        and abs((candidate.first_seen - s.first_seen).days) <= window_days
    ]
    members = [*cluster, candidate]
    if len({s.url for s in members}) < 2:
        return False
    dates = sorted({s.first_seen for s in members})
    if len(dates) < 2:
        return False
    return (dates[-1] - dates[0]).days >= min_span_days
