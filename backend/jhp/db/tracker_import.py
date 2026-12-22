"""Import a legacy tracker database (backend/store.py `tracker.db`) into the new schema.

Read-only on the legacy file. Each legacy job becomes one job with origin 'import', its status kept
(user-owned statuses included), one status_events row from source 'import', its url keys, its source
labels and at most MAX_CONTACTS contacts. Re-running skips jobs already imported (same url key, or same
company/role/first-seen), so an interrupted import can simply be run again.
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Engine, insert, select

from contracts import tables
from contracts.models import JOB_STATUSES, MAX_CONTACTS
from jhp.db._time import to_text, utc_now
from jhp.db.engine import write_transaction

_LEGACY_ID = re.compile(r"^JOB-(\d+)$")
MAX_TEXT = 10000


@dataclass
class ImportReport:
    imported: int = 0
    skipped_existing: int = 0
    skipped_invalid: int = 0
    contacts: int = 0
    notes: list[str] = field(default_factory=list)


def _ts(value: str | None, fallback: str) -> str:
    """Legacy timestamps are naive local-time ISO text; they are stored as UTC-labelled text (the offset is unknown)."""
    if not value:
        return fallback
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return fallback
    return to_text(parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC))


def _text(value: object, limit: int = MAX_TEXT) -> str | None:
    return str(value)[:limit] if value not in (None, "") else None


def import_legacy_tracker(engine: Engine, legacy_path: Path) -> ImportReport:
    report = ImportReport()
    source = sqlite3.connect(f"file:{legacy_path.as_posix()}?mode=ro", uri=True)
    source.row_factory = sqlite3.Row
    try:
        legacy_jobs = source.execute("SELECT * FROM jobs ORDER BY job_id").fetchall()
        legacy_urls = [dict(r) for r in source.execute("SELECT url_key, job_id FROM job_urls")]
        legacy_contacts = [dict(r) for r in source.execute("SELECT * FROM contacts ORDER BY id")]
    finally:
        source.close()
    keys_by_job: dict[str, list[str]] = {}
    for row in legacy_urls:
        keys_by_job.setdefault(row["job_id"], []).append(row["url_key"])
    contacts_by_job: dict[str, list[dict]] = {}
    for row in legacy_contacts:
        contacts_by_job.setdefault(row["job_id"], []).append(row)
    now = to_text(utc_now())
    with write_transaction(engine) as conn:
        highest = max((int(m.group(1)) for (j,) in conn.execute(select(tables.jobs.c.job_id))
                       if (m := re.match(r"^J-(\d+)$", j))), default=0)
        for legacy in legacy_jobs:
            match = _LEGACY_ID.match(legacy["job_id"] or "")
            if not match or not (legacy["company"] and legacy["role"]):
                report.skipped_invalid += 1
                continue
            keys = keys_by_job.get(legacy["job_id"], [])
            first_seen = _ts(legacy["first_seen"], now)
            duplicate = (keys and conn.execute(select(tables.job_url_keys.c.job_id).where(
                tables.job_url_keys.c.url_key.in_(keys)).limit(1)).first()) or conn.execute(select(tables.jobs.c.job_id).where(
                    tables.jobs.c.company_key == legacy["company_key"], tables.jobs.c.role_key == legacy["role_key"],
                    tables.jobs.c.first_seen == first_seen).limit(1)).first()
            if duplicate:
                report.skipped_existing += 1
                continue
            highest += 1
            job_id = f"J-{highest:04d}"
            status = legacy["status"] if legacy["status"] in JOB_STATUSES else "Needs scoring"
            score = legacy["score"] if isinstance(legacy["score"], (int, float)) and 0 <= legacy["score"] <= 5 else None
            conn.execute(insert(tables.jobs).values(
                job_id=job_id, first_seen=first_seen, company=_text(legacy["company"], 200), company_key=legacy["company_key"],
                domain=_text(legacy["domain"], 200), role=_text(legacy["role"], 300), role_key=legacy["role_key"],
                location=_text(legacy["location"], 200), city_key=legacy["city_key"], work_mode=_text(legacy["work_mode"], 20),
                url=_text(legacy["url"], 2048), apply_url=_text(legacy["apply_url"], 2048), visa_note=_text(legacy["visa_note"]),
                is_agency=0, origin="import", status=status, score_5=score, fit_summary=_text(legacy["fit_summary"]),
                gaps=_text(legacy["gaps"]), cv_flag=_text(legacy["cv_flag"], 40),
                prepared_at=_ts(legacy["prepared_date"], "") or None, applied_at=_ts(legacy["applied_date"], "") or None,
                emailed_at=_ts(legacy["emailed_date"], "") or None, linkedin_at=_ts(legacy["linkedin_date"], "") or None,
                folder=_text(legacy["folder"], 500), notes=_text(legacy["notes"]), updated_by="import", created_at=first_seen))
            conn.execute(insert(tables.status_events).values(
                job_id=job_id, from_status=None, to_status=status, source="import", note="imported from the legacy tracker", at=now))
            for key in keys:
                conn.execute(insert(tables.job_url_keys).values(url_key=key, job_id=job_id, seen_at=first_seen))
            for label in _labels(legacy["sources"]):
                conn.execute(insert(tables.job_sources).values(job_id=job_id, label=label[:80], url=_text(legacy["url"], 2048),
                                                              seen_at=first_seen))
            for contact in contacts_by_job.get(legacy["job_id"], [])[:MAX_CONTACTS]:
                conn.execute(insert(tables.contacts).values(
                    job_id=job_id, name=_text(contact["name"], 200), title=_text(contact["title"], 200),
                    email=_text(contact["email"], 254), linkedin_url=_text(contact["linkedin_url"], 2048),
                    source="apollo" if contact["source"] == "apollo" else "manual", credit_used=int(contact["credit_used"] or 0),
                    email_subject=_text(contact["email_subject"], 200), email_body=_text(contact["email_body"], 4000),
                    contacted_at=_ts(contact["contacted_date"], "") or None, created_at=now))
                report.contacts += 1
            report.imported += 1
    return report


def _labels(raw: str | None) -> list[str]:
    try:
        parsed = json.loads(raw or "[]")
    except ValueError:
        return []
    return [str(x) for x in parsed if x][:10] if isinstance(parsed, list) else []
