"""SQL access for the tables WP3 owns (inbox, postings) and read access to jobs for matching.

Writes to jobs, job_url_keys, job_sources and status_events never happen here: they go through JobsRepo
(contracts.ports). Everything is parameterised SQLAlchemy Core; values never reach SQL text.
"""
from __future__ import annotations

import json
from urllib.parse import urlsplit
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from contracts import tables
from contracts.models import SourceConfig
from pydantic import ValidationError
from sqlalchemy import Engine, and_, bindparam, or_, select, update

from jhp.domain.url_key import normalize_url
from jhp.security.gate import severity_rank
from jhp.domain.dedup import KnownJob, Sighting, source_host, to_date


@dataclass(frozen=True)
class InboxRow:
    id: int
    origin: str
    source_id: int | None
    payload: str
    attempts: int = 0
    claim: str = ""  # the processed_at marker this consumer holds on the row


CLAIM_PREFIX = "claim:"
CLAIM_TTL = timedelta(minutes=10)  # a consumer that died holding a claim loses it after this
MAX_ATTEMPTS = 3


def _attempts(result: str | None) -> int:
    try:
        value = json.loads(result or "{}")
        n = value.get("attempts", 0) if isinstance(value, dict) else 0
        return n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else 0
    except ValueError:
        return 0


class InboxStore:
    """The inbox as a queue with claims. A row is pending while processed_at is NULL or holds a stale claim marker
    (`claim:<iso time>`); a consumer takes it with a conditional UPDATE and only the winner (rowcount 1) works on
    it, so two consumers never ingest the same row. Finished rows carry a plain ISO timestamp and a result."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def claim(self, limit: int, now: datetime, exclude: Collection[int] = ()) -> list[InboxRow]:
        """Take up to `limit` pending rows (not in `exclude`). Claiming costs a row nothing: attempts are counted by
        start_attempt, just before THAT row is worked on, so rows waiting in a batch are never penalised."""
        t = tables.inbox
        marker = f"{CLAIM_PREFIX}{now.isoformat()}"
        stale = f"{CLAIM_PREFIX}{(now - CLAIM_TTL).isoformat()}"
        pending = or_(t.c.processed_at.is_(None), and_(t.c.processed_at.like(f"{CLAIM_PREFIX}%"), t.c.processed_at < stale))
        candidates = (select(t.c.id, t.c.processed_at, t.c.origin, t.c.source_id, t.c.payload, t.c.result)
                      .where(pending, t.c.id.notin_(list(exclude)) if exclude else True).order_by(t.c.id).limit(max(0, limit)))
        claimed: list[InboxRow] = []
        with self.engine.begin() as conn:
            for row_id, current, origin, source_id, payload, result in conn.execute(candidates).all():
                guard = t.c.processed_at.is_(None) if current is None else t.c.processed_at == current
                won = conn.execute(update(t).where(and_(t.c.id == row_id, guard)).values(processed_at=marker)).rowcount
                if won == 1:
                    claimed.append(InboxRow(row_id, origin, source_id, payload, _attempts(result), marker))
        return claimed

    def start_attempt(self, row: InboxRow, now: datetime) -> int | None:
        """Count one attempt on a claimed row, right before it is processed. None when the row has used all
        MAX_ATTEMPTS: it is finished as rejected/internal_error instead (a poison row cannot loop forever, and a crash
        mid-row still counts because the attempt is written before the work starts)."""
        t = tables.inbox
        attempts = row.attempts + 1
        mine = and_(t.c.id == row.id, t.c.processed_at == row.claim)
        with self.engine.begin() as conn:
            if attempts > MAX_ATTEMPTS:
                gave_up = {"status": "rejected", "job_id": None, "reasons": ["internal_error"]}
                conn.execute(update(t).where(mine).values(processed_at=now.isoformat(), result=json.dumps(gave_up)))
                return None
            conn.execute(update(t).where(mine).values(result=json.dumps({"status": "attempt", "attempts": attempts})))
        return attempts

    def mark_processed(self, row: InboxRow, result_json: str, at: datetime) -> bool:
        """Finish a row this consumer claimed. False (nothing written) when the claim is no longer ours."""
        t = tables.inbox
        stmt = (update(t).where(and_(t.c.id == row.id, t.c.processed_at == row.claim))
                .values(processed_at=at.isoformat(), result=result_json))
        with self.engine.begin() as conn:
            return conn.execute(stmt).rowcount == 1

    def release(self, row: InboxRow, attempts: int, error: str) -> bool:
        """Give a failed row back for a later retry, remembering how often it failed (error = exception type only)."""
        t = tables.inbox
        stmt = (update(t).where(and_(t.c.id == row.id, t.c.processed_at == row.claim))
                .values(processed_at=None, result=json.dumps({"status": "retry", "attempts": attempts, "error": error[:60]})))
        with self.engine.begin() as conn:
            return conn.execute(stmt).rowcount == 1


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


@dataclass(frozen=True)
class PostingWrite:
    source_id: int | None
    url_key: str
    url: str
    apply_url: str | None
    company: str
    company_key: str
    role: str
    role_key: str
    location: str | None
    city_key: str
    work_mode: str | None
    remote_scope: list[str] | None
    requisition_id: str | None
    listing_identity: dict[str, str] | None
    country: str | None
    salary: dict[str, object] | None
    posted_at: datetime | None
    closes_at: datetime | None
    lang: str | None
    description_text: str
    description_hash: str
    trust_score: float
    trust_flags: list[str]
    guard_report: dict[str, object]
    is_agency: bool
    seen_at: datetime


class PostingStore:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def upsert(self, p: PostingWrite) -> tuple[int, bool]:
        """Insert the posting, or refresh the row of the SAME page. (posting_id, created)

        A canonical key can be shared by different sites (an `gh_jid` query parameter is honoured on any host), so a
        sighting refreshes an existing row only when its normalised URL is the stored row's URL; any other page is
        stored as its own row keyed by its normalised URL and can never overwrite another page's trust or guard record.
        A refresh never lowers the guard severity of an unchanged description (sticky); a changed description was
        guarded afresh, so its own result stands and the description is refreshed.
        """
        t = tables.postings
        key = p.url_key
        with self.engine.begin() as conn:
            row = conn.execute(select(t).where(t.c.url_key == key)).mappings().first()
            if row is not None and not _same_page(row["url"], p.url):
                key = normalize_url(p.url) or p.url
                row = conn.execute(select(t).where(t.c.url_key == key)).mappings().first()
            if row is not None:
                conn.execute(update(t).where(t.c.id == row["id"]).values(**_refresh_values(row, p)))
                return int(row["id"]), False
            p = replace(p, url_key=key)
            result = conn.execute(t.insert().values(
                source_id=p.source_id, url_key=p.url_key, url=p.url, apply_url=p.apply_url, company=p.company,
                company_key=p.company_key, role=p.role, role_key=p.role_key, location=p.location, city_key=p.city_key,
                work_mode=p.work_mode, remote_scope=json.dumps(p.remote_scope) if p.remote_scope else None,
                requisition_id=p.requisition_id,
                listing_identity=json.dumps(p.listing_identity) if p.listing_identity else None, country=p.country,
                salary=json.dumps(p.salary) if p.salary else None, posted_at=_iso(p.posted_at),
                closes_at=_iso(p.closes_at), first_seen_at=p.seen_at.isoformat(), last_seen_at=p.seen_at.isoformat(),
                lang=p.lang, description_text=p.description_text, description_hash=p.description_hash,
                trust_score=p.trust_score, trust_flags=json.dumps(p.trust_flags),
                guard_report=json.dumps(p.guard_report), is_agency=int(p.is_agency), liveness=None))
            return int(result.inserted_primary_key[0]), True

    def get(self, posting_id: int) -> dict[str, object] | None:
        with self.engine.connect() as conn:
            row = conn.execute(select(tables.postings).where(tables.postings.c.id == posting_id)).mappings().first()
        return dict(row) if row else None

    def history(self, company_key: str) -> list[Sighting]:
        t = tables.postings
        stmt = select(t.c.company_key, t.c.role_key, t.c.url, t.c.first_seen_at).where(t.c.company_key == company_key)
        out: list[Sighting] = []
        with self.engine.connect() as conn:
            for ckey, rkey, url, first in conn.execute(stmt):
                seen = to_date(first)
                if seen is not None and url:
                    out.append(Sighting(ckey, rkey, url, seen, source_host(url)))
        return out

    def set_liveness(self, posting_id: int, liveness_json: str, closed_at: datetime | None) -> None:
        with self.engine.begin() as conn:
            conn.execute(update(tables.postings).where(tables.postings.c.id == posting_id)
                         .values(liveness=liveness_json, closed_at=_iso(closed_at)))

    def source_location_policy(self, source_id: int | None) -> str:
        """SourceConfig.location_policy of the posting's source; 'standard' when unknown or unreadable."""
        if source_id is None:
            return "standard"
        with self.engine.connect() as conn:
            raw = conn.execute(select(tables.sources.c.config).where(tables.sources.c.id == source_id)).scalar_one_or_none()
        try:
            return SourceConfig.model_validate(json.loads(raw or "{}")).location_policy
        except (ValueError, ValidationError):
            return "standard"


class SqlJobIndex:
    """JobIndex over jobs, job_url_keys and the job's posting (read-only)."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    @staticmethod
    def _known(row: tuple) -> KnownJob:
        job_id, status, ckey, rkey, role, city, req, url = row
        return KnownJob(job_id, status, ckey or "", rkey or "", role or "", city or "",
                        frozenset({req.upper()}) if req else frozenset(), url or "")

    def _columns(self):
        j, p = tables.jobs, tables.postings
        return [j.c.job_id, j.c.status, j.c.company_key, j.c.role_key, j.c.role, j.c.city_key, p.c.requisition_id, j.c.url]

    def find_by_url_keys(self, keys: Sequence[str]) -> KnownJob | None:
        if not keys:
            return None
        j, p, k = tables.jobs, tables.postings, tables.job_url_keys
        stmt = (select(*self._columns()).select_from(k.join(j, j.c.job_id == k.c.job_id).outerjoin(p, p.c.id == j.c.posting_id))
                .where(k.c.url_key.in_(bindparam("keys", expanding=True))).order_by(j.c.job_id).limit(1))
        with self.engine.connect() as conn:
            row = conn.execute(stmt, {"keys": list(keys)}).first()
        return self._known(tuple(row)) if row else None

    def jobs_for_company(self, company_key: str) -> list[KnownJob]:
        j, p = tables.jobs, tables.postings
        stmt = (select(*self._columns()).select_from(j.outerjoin(p, p.c.id == j.c.posting_id))
                .where(j.c.company_key == company_key).order_by(j.c.job_id))
        with self.engine.connect() as conn:
            return [self._known(tuple(r)) for r in conn.execute(stmt)]






def _same_page(stored_url: str | None, new_url: str) -> bool:
    if not stored_url:
        return False
    return normalize_url(stored_url) == normalize_url(new_url) and (urlsplit(stored_url).hostname or "").lower() == (
        urlsplit(new_url).hostname or "").lower()


def _loads_dict(raw: str | None) -> dict:
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {}
    except ValueError:
        return {}


def _refresh_values(row, p: PostingWrite) -> dict:
    """Column values for a re-sighting of the same page.

    The guard result is sticky for the life of the row: the highest severity ever seen (with the counts and excerpts
    that justified it), the union of trust flags and the lowest trust score are kept, so editing one character of a
    description cannot launder a flagged posting. A changed description is stored (it is re-guarded before every
    model call anyway); its filters and signals replace the old ones."""
    values: dict = {"last_seen_at": p.seen_at.isoformat(), "closed_at": None}
    if row["description_hash"] != p.description_hash:
        values.update(description_text=p.description_text, description_hash=p.description_hash)
    stored_report = _loads_dict(row["guard_report"])
    report = dict(p.guard_report)
    if severity_rank(stored_report.get("severity")) > severity_rank(report.get("severity")):
        for key in ("severity", "verdict", "counts", "excerpts"):
            if key in stored_report:
                report[key] = stored_report[key]
    flags = list(dict.fromkeys([*json.loads(row["trust_flags"] or "[]"), *p.trust_flags]))
    score = min(p.trust_score, row["trust_score"] if row["trust_score"] is not None else 1.0)
    values.update(trust_score=score, trust_flags=json.dumps(flags[:20]), guard_report=json.dumps(report))
    return values
