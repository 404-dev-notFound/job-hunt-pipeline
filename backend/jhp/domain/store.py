"""SQL access for the tables WP3 owns (inbox, postings) and read access to jobs for matching.

Writes to jobs, job_url_keys, job_sources and status_events never happen here: they go through JobsRepo
(contracts.ports). Everything is parameterised SQLAlchemy Core; values never reach SQL text.
"""
from __future__ import annotations

import json
from urllib.parse import urlsplit
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from contracts import tables
from contracts.models import SourceConfig
from pydantic import ValidationError
from sqlalchemy import Engine, and_, bindparam, exists, or_, select, update

from jhp.db.engine import write_transaction
from jhp.domain.description import REPORT_KEY, has_description
from jhp.domain.url_key import normalize_url
from jhp.security.gate import GuardOutcome, severity_rank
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

    @staticmethod
    def _pending(now: datetime):
        t = tables.inbox
        stale = f"{CLAIM_PREFIX}{(now - CLAIM_TTL).isoformat()}"
        return or_(t.c.processed_at.is_(None), and_(t.c.processed_at.like(f"{CLAIM_PREFIX}%"), t.c.processed_at < stale))

    def pending_ids(self, limit: int, now: datetime) -> list[int]:
        """The next rows to work on: never tried ones first (oldest first), then the ones that failed before, so rows that
        keep failing cannot hold up the rest."""
        t = tables.inbox
        with self.engine.connect() as conn:
            return list(conn.execute(select(t.c.id).where(self._pending(now)).order_by(t.c.result.is_not(None), t.c.id)
                                     .limit(max(0, limit))).scalars())

    def claim(self, limit: int, now: datetime, only: Collection[int] | None = None) -> list[InboxRow]:
        """Take up to `limit` pending rows (of `only`, when given). Claiming costs a row nothing: attempts are counted by
        start_attempt, just before THAT row is worked on, so rows waiting in a batch are never penalised."""
        t = tables.inbox
        marker = f"{CLAIM_PREFIX}{now.isoformat()}"
        candidates = (select(t.c.id, t.c.processed_at, t.c.origin, t.c.source_id, t.c.payload, t.c.result)
                      .where(self._pending(now), True if only is None else t.c.id.in_(list(only))).order_by(t.c.id).limit(max(0, limit)))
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

    @staticmethod
    def report(row: Mapping[str, object]) -> dict[str, object]:
        """The stored guard report of a posting row ({} when unreadable)."""
        return _loads_dict(str(row["guard_report"] or "{}"))

    def find_page(self, url_key: str, url: str) -> dict[str, object] | None:
        """The stored posting of exactly this page, or None."""
        t = tables.postings
        with self.engine.connect() as conn:
            for key in dict.fromkeys((url_key, normalize_url(url) or url)):
                row = conn.execute(select(t).where(t.c.url_key == key)).mappings().first()
                if row is not None and _same_page(row["url"], url):
                    return dict(row)
        return None

    def attach_description(self, posting_id: int, outcome: GuardOutcome, filters: dict[str, object]) -> bool:
        """Store a description fetched (or pasted) for a posting that has none. `filters` are the report fields read from the
        text. False when the posting is gone or got a description in the meantime (nothing is written)."""
        t = tables.postings
        with self.engine.begin() as conn:
            row = conn.execute(select(t).where(t.c.id == posting_id)).mappings().first()
            if row is None or has_description(row["description_text"]):
                return False
            guard = _sticky_guard(row, {**outcome.guard_report, **filters}, list(outcome.trust_flags), outcome.trust_score)
            conn.execute(update(t).where(t.c.id == posting_id).values(
                description_text=outcome.description_text, description_hash=outcome.description_hash, **guard))
        return True

    def mark_description_unavailable(self, posting_id: int, reason: str) -> None:
        t = tables.postings
        with self.engine.begin() as conn:
            row = conn.execute(select(t.c.guard_report).where(t.c.id == posting_id)).first()
            if row is not None:
                report = {**_loads_dict(row.guard_report), REPORT_KEY: {"status": "unavailable", "reason": reason}}
                conn.execute(update(t).where(t.c.id == posting_id).values(guard_report=json.dumps(report)))

    def without_job(self, after_id: int, limit: int) -> list[dict[str, object]]:
        """Open postings that belong to no job, in id order. One that was merged into a job is known by its URL key."""
        t, j, k = tables.postings, tables.jobs, tables.job_url_keys
        stmt = (select(t).where(t.c.id > after_id, t.c.closed_at.is_(None), ~exists().where(j.c.posting_id == t.c.id),
                                ~exists().where(k.c.url_key == t.c.url_key)).order_by(t.c.id).limit(limit))
        with self.engine.connect() as conn:
            return [dict(row) for row in conn.execute(stmt).mappings()]

    def record_verdicts(self, verdicts: Mapping[int, Mapping[str, object]]) -> None:
        """Replace what the filters said (`filters`, `visa_signal`, `relocation_signal`) in the guard reports of stored
        postings, in one transaction. The rest of the report is left alone."""
        t = tables.postings
        with write_transaction(self.engine) as conn:
            for posting_id, verdict in verdicts.items():
                stored = conn.execute(select(t.c.guard_report).where(t.c.id == posting_id)).scalar_one_or_none()
                conn.execute(update(t).where(t.c.id == posting_id).values(guard_report=json.dumps({**_loads_dict(stored), **verdict})))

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


def _sticky_guard(row, fresh_report: dict[str, object], fresh_flags: list[str], fresh_score: float) -> dict[str, object]:
    """Guard columns after a new look at a stored page: the highest severity ever seen (with the counts and excerpts that
    justified it), the union of trust flags and the lowest trust score are kept."""
    stored_report, report = _loads_dict(row["guard_report"]), dict(fresh_report)
    if severity_rank(stored_report.get("severity")) > severity_rank(report.get("severity")):
        for key in ("severity", "verdict", "counts", "excerpts"):
            if key in stored_report:
                report[key] = stored_report[key]
    flags = list(dict.fromkeys([*json.loads(row["trust_flags"] or "[]"), *fresh_flags]))
    score = min(fresh_score, row["trust_score"] if row["trust_score"] is not None else 1.0)
    return {"trust_score": score, "trust_flags": json.dumps(flags[:20]), "guard_report": json.dumps(report)}


SKIPPED_VISA = "skipped_visa"  # the one filter that reads the description


def _keep_text_signals(stored: dict, report: dict) -> dict:
    """`report` of a sighting without a description, with what the stored description said about visas and relocation."""
    kept = {key: stored[key] for key in ("visa_signal", "relocation_signal") if key in stored}
    filters = [f for f in report.get("filters") or [] if f != SKIPPED_VISA]
    if SKIPPED_VISA in (stored.get("filters") or []):
        filters.append(SKIPPED_VISA)
    return {**report, **kept, "filters": filters}


def _refresh_values(row, p: PostingWrite) -> dict:
    """Column values for a re-sighting of the same page.

    The guard result is sticky for the life of the row, so editing one character of a description cannot launder a flagged
    posting. A changed description is stored (it is re-guarded before every model call anyway); its filters and signals
    replace the old ones. The exception: a list or an alert that names the posting without its text never replaces a
    description that was already read."""
    values: dict = {"last_seen_at": p.seen_at.isoformat(), "closed_at": None}
    report, stored = dict(p.guard_report), _loads_dict(row["guard_report"])
    if has_description(row["description_text"]) and not has_description(p.description_text):
        report = _keep_text_signals(stored, report)
    elif row["description_hash"] != p.description_hash:
        values.update(description_text=p.description_text, description_hash=p.description_hash)
    if REPORT_KEY in stored and not has_description(p.description_text) and not has_description(row["description_text"]):
        report[REPORT_KEY] = stored[REPORT_KEY]
    values.update(_sticky_guard(row, report, p.trust_flags, p.trust_score))
    return values
