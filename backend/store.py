"""SQLite source of truth for every job the pipeline has seen."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

from normalize import city_key, company_key, role_key, title_similarity, url_key

APPLY_THRESHOLD = 4.0
FUZZY_TITLE_MIN = 0.9
MAX_NOTE_CHARS = 200
MAX_CONTACTS = 2

USER_OWNED_STATUSES = frozenset({"Applied", "Skipped", "Interview", "Rejected", "Offer"})
SYSTEM_STATUSES = ("Needs scoring", "Below threshold", "Queued", "Ready to review")
VALID_STATUSES = frozenset(SYSTEM_STATUSES) | USER_OWNED_STATUSES
RESCORABLE_STATUSES = frozenset({"Needs scoring", "Below threshold", "Queued"})
USER_COLUMNS = ("status", "notes", "applied_date", "emailed_date", "linkedin_date")
REQUIRED_FIELDS = ("source", "company", "role")
FILLABLE_FIELDS = ("location", "apply_url", "domain", "work_mode", "visa_note", "fit_summary", "gaps")
SCORE_FIELDS = ("score_career_ops", "score_ai_job_search")
LEVEL_TOKENS = frozenset({"i", "ii", "iii", "iv", "v", "1", "2", "3", "4", "senior", "staff", "lead", "principal",
                          "junior", "head", "manager", "director", "intern", "associate"})
NOT_USER_SETTABLE = frozenset({"Needs scoring"})

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  job_id TEXT PRIMARY KEY, first_seen TEXT, sources TEXT, company TEXT, company_key TEXT,
  domain TEXT DEFAULT '', role TEXT, role_key TEXT, location TEXT DEFAULT '', city_key TEXT,
  work_mode TEXT DEFAULT '', url TEXT DEFAULT '', apply_url TEXT DEFAULT '',
  visa_note TEXT DEFAULT '', score_career_ops REAL, score_ai_job_search REAL, score REAL,
  fit_summary TEXT DEFAULT '', gaps TEXT DEFAULT '', status TEXT, possible_duplicate INTEGER DEFAULT 0,
  folder TEXT DEFAULT '', cv_path TEXT DEFAULT '', cv_flag TEXT DEFAULT '', answers_path TEXT DEFAULT '',
  linkedin_name TEXT DEFAULT '', linkedin_title TEXT DEFAULT '', linkedin_url TEXT DEFAULT '',
  linkedin_note TEXT DEFAULT '', prepared_date TEXT DEFAULT '', applied_date TEXT DEFAULT '',
  emailed_date TEXT DEFAULT '', linkedin_date TEXT DEFAULT '', notes TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS job_urls (url_key TEXT PRIMARY KEY, job_id TEXT, seen_at TEXT);
CREATE TABLE IF NOT EXISTS contacts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT, company TEXT, name TEXT, title TEXT,
  email TEXT, linkedin_url TEXT, source TEXT, credit_used INTEGER DEFAULT 0,
  email_subject TEXT, email_body TEXT, contacted_date TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS runs (
  run_at TEXT, sources TEXT, found INTEGER, new INTEGER, qualified INTEGER,
  prepared INTEGER, skipped TEXT, apollo_credits INTEGER, notes TEXT
);
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="minutes")


def _clean(value: Any) -> Any:
    """Scrapers on Windows sometimes emit U+FFFD for dashes; store a plain hyphen instead."""
    return value.replace("�", "-").strip() if isinstance(value, str) else value


def combined_score(career_ops: float | None, ai_job_search: float | None) -> float | None:
    values = [v for v in (career_ops, None if ai_job_search is None else ai_job_search / 20) if v is not None]
    return round(max(values), 2) if values else None


class Store:
    def __init__(self, path: str) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # ---------- reads ----------
    def _row(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        job = dict(row)
        if "sources" in job:
            job["sources"] = json.loads(job["sources"] or "[]")
        return job

    def get(self, job_id: str) -> dict[str, Any] | None:
        return self._row(self.db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone())

    def all_jobs(self) -> list[dict[str, Any]]:
        return [self._row(r) for r in self.db.execute("SELECT * FROM jobs ORDER BY job_id")]

    def contacts(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.execute("SELECT * FROM contacts ORDER BY id")]

    def runs(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.execute("SELECT * FROM runs ORDER BY run_at DESC")]

    def seen_url_keys(self, hours: int) -> list[str]:
        since = (datetime.now() - timedelta(hours=hours)).isoformat(timespec="minutes")
        rows = self.db.execute("SELECT url_key FROM job_urls WHERE seen_at >= ?", (since,))
        return [r["url_key"] for r in rows]

    def queue(self, limit: int = 5) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT * FROM jobs WHERE status='Queued' ORDER BY score DESC, first_seen ASC, job_id ASC LIMIT ?",
            (limit,),
        )
        return [self._row(r) for r in rows]

    def needs_scoring(self) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM jobs WHERE status='Needs scoring' ORDER BY job_id")
        return [self._row(r) for r in rows]

    # ---------- matching ----------
    @staticmethod
    def _singular_tokens(rkey: str) -> frozenset[str]:
        return frozenset(t[:-1] if len(t) > 3 and t.endswith("s") else t for t in rkey.split())

    def _match(self, c: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """Return (job, mode): mode is 'exact', 'fuzzy' (merge, flagged), 'near' (new row, flagged) or 'none'."""
        ukey = url_key(c.get("url", ""))
        if ukey:
            hit = self.db.execute("SELECT job_id FROM job_urls WHERE url_key=?", (ukey,)).fetchone()
            if hit:
                return self.get(hit["job_id"]), "exact"
        ckey, rkey, city = company_key(c["company"]), role_key(c["role"]), city_key(c.get("location", ""))
        same_company = [self._row(r) for r in self.db.execute("SELECT * FROM jobs WHERE company_key=?", (ckey,))]
        same_city = [j for j in same_company if j["city_key"] == city or not city or not j["city_key"]]
        for job in same_city:
            if job["role_key"] == rkey:
                return job, "exact"
        for job in same_city:
            if self._singular_tokens(job["role_key"]) == self._singular_tokens(rkey):
                return job, "fuzzy"
        levels = self._singular_tokens(rkey) & LEVEL_TOKENS
        for job in same_city:
            if (self._singular_tokens(job["role_key"]) & LEVEL_TOKENS) == levels and                     title_similarity(job["role"], c["role"]) >= FUZZY_TITLE_MIN:
                return job, "near"
        return None, "none"

    @staticmethod
    def _invalid_reason(c: Any) -> str | None:
        if not isinstance(c, dict):
            return "candidate is not an object"
        missing = [f for f in REQUIRED_FIELDS if not isinstance(c.get(f), str) or not c[f].strip()]
        if missing:
            return f"missing {missing}"
        for f in SCORE_FIELDS:
            if c.get(f) is not None:
                try:
                    float(c[f])
                except (TypeError, ValueError):
                    return f"{f} is not a number: {c[f]!r}"
        for f in ("location", "url") + FILLABLE_FIELDS:
            if c.get(f) is not None and not isinstance(c[f], str):
                return f"{f} must be text"
        return None

    def _next_id(self) -> str:
        row = self.db.execute("SELECT MAX(CAST(SUBSTR(job_id, 5) AS INTEGER)) AS n FROM jobs").fetchone()
        return f"JOB-{(row['n'] or 0) + 1:04d}"

    def _remember_url(self, url: str, job_id: str) -> None:
        ukey = url_key(url)
        if ukey:
            self.db.execute("INSERT OR IGNORE INTO job_urls VALUES (?,?,?)", (ukey, job_id, _now()))

    # ---------- writes ----------
    def ingest(self, candidates: Iterable[dict[str, Any]]) -> dict[str, list[str]]:
        result: dict[str, list[Any]] = {"new": [], "merged": [], "blocked": [], "invalid": []}
        for index, raw in enumerate(candidates):
            reason = self._invalid_reason(raw)
            if reason:
                result["invalid"].append({"index": index, "reason": reason})
                continue
            c = {k: _clean(v) for k, v in raw.items()}
            job, mode = self._match(c)
            if job is None or mode == "near":
                job_id = self._insert(c)
                if mode == "near":
                    self.db.execute("UPDATE jobs SET possible_duplicate=1, notes=? WHERE job_id=?",
                                    (f"Possible duplicate of {job['job_id']}", job_id))
                result["new"].append(job_id)
            elif job["status"] in USER_OWNED_STATUSES:
                self._remember_url(c.get("url", ""), job["job_id"])
                result["blocked"].append(job["job_id"])
                continue
            else:
                job_id = job["job_id"]
                self._merge(job, c, mode == "fuzzy")
                if job_id not in result["merged"]:
                    result["merged"].append(job_id)
            self._remember_url(c.get("url", ""), job_id)
            scores = {k: float(c[k]) for k in SCORE_FIELDS if c.get(k) is not None}
            if job is not None and mode != "near":  # a merge keeps the higher score on each scale
                scores = {k: max(v, job[k]) if job.get(k) is not None else v for k, v in scores.items()}
            self._apply_scores(job_id, scores)
        self.db.commit()
        return result

    def _insert(self, c: dict[str, Any]) -> str:
        job_id = self._next_id()
        self.db.execute(
            """INSERT INTO jobs (job_id, first_seen, sources, company, company_key, role, role_key,
               location, city_key, url, status) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (job_id, _now(), json.dumps([c["source"]]), c["company"].strip(), company_key(c["company"]),
             c["role"].strip(), role_key(c["role"]), c.get("location", ""), city_key(c.get("location", "")),
             c.get("url", ""), "Needs scoring"),
        )
        self._fill(job_id, {f: c.get(f) for f in FILLABLE_FIELDS}, only_empty=False)
        return job_id

    def _merge(self, job: dict[str, Any], c: dict[str, Any], fuzzy: bool) -> None:
        sources = job["sources"] + ([c["source"]] if c["source"] not in job["sources"] else [])
        self.db.execute(
            "UPDATE jobs SET sources=?, possible_duplicate=MAX(possible_duplicate, ?) WHERE job_id=?",
            (json.dumps(sources), int(fuzzy), job["job_id"]),
        )
        fields = {f: c.get(f) for f in FILLABLE_FIELDS}
        fields["url"] = c.get("url")
        self._fill(job["job_id"], fields, only_empty=True)

    def _fill(self, job_id: str, fields: dict[str, Any], only_empty: bool) -> None:
        current = self.get(job_id) or {}
        for field, value in fields.items():
            if value in (None, ""):
                continue
            if only_empty and current.get(field):
                continue
            self.db.execute(f"UPDATE jobs SET {field}=? WHERE job_id=?", (value, job_id))

    def _apply_scores(self, job_id: str, item: dict[str, Any]) -> None:
        job = self.get(job_id)
        if job is None:
            raise KeyError(job_id)
        for field in SCORE_FIELDS:
            if item.get(field) is not None:
                job[field] = float(item[field])
        score = combined_score(job["score_career_ops"], job["score_ai_job_search"])
        self.db.execute(
            "UPDATE jobs SET score_career_ops=?, score_ai_job_search=?, score=? WHERE job_id=?",
            (job["score_career_ops"], job["score_ai_job_search"], score, job_id),
        )
        self._fill(job_id, {f: item.get(f) for f in ("fit_summary", "gaps", "visa_note")}, only_empty=False)
        if job["status"] not in RESCORABLE_STATUSES or score is None:
            return
        reason = item.get("filter_fail")
        if reason:
            gaps = "; ".join(x for x in (f"Filtered: {reason}", (self.get(job_id) or {}).get("gaps")) if x)
            self.db.execute("UPDATE jobs SET gaps=? WHERE job_id=?", (gaps, job_id))
        status = "Queued" if score >= APPLY_THRESHOLD and not reason else "Below threshold"
        self.db.execute("UPDATE jobs SET status=? WHERE job_id=?", (status, job_id))

    def set_scores(self, items: Iterable[dict[str, Any]]) -> None:
        for item in items:
            self._apply_scores(item["job_id"], item)
        self.db.commit()

    def save_prep(self, item: dict[str, Any]) -> None:
        job = self.get(item["job_id"])
        if job is None:
            raise KeyError(item["job_id"])
        if len(item.get("linkedin_note") or "") > MAX_NOTE_CHARS:
            raise ValueError(f"LinkedIn note over {MAX_NOTE_CHARS} chars")
        contacts = item.get("contacts") or []
        if len(contacts) > MAX_CONTACTS:
            raise ValueError(f"more than {MAX_CONTACTS} contacts")
        fields = ("folder", "cv_path", "cv_flag", "answers_path", "linkedin_name", "linkedin_title",
                  "linkedin_url", "linkedin_note")
        self._fill(item["job_id"], {f: item.get(f) for f in fields}, only_empty=False)
        self.db.execute("DELETE FROM contacts WHERE job_id=?", (item["job_id"],))
        for p in contacts:
            self.db.execute(
                """INSERT INTO contacts (job_id, company, name, title, email, linkedin_url, source,
                   credit_used, email_subject, email_body) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (item["job_id"], job["company"], p.get("name", ""), p.get("title", ""), p.get("email", ""),
                 p.get("linkedin_url", ""), p.get("source", "apollo"), int(p.get("credit_used") or 0),
                 p.get("email_subject", ""), p.get("email_body", "")),
            )
        status = job["status"] if job["status"] in USER_OWNED_STATUSES else "Ready to review"
        self.db.execute("UPDATE jobs SET status=?, prepared_date=? WHERE job_id=?",
                        (status, _now(), item["job_id"]))
        self.db.commit()

    def apply_user_edits(self, rows: Iterable[dict[str, Any]]) -> int:
        changed = 0
        for row in rows:
            job = self.get(str(row.get("job_id", "")))
            if job is None:
                continue
            updates = {}
            for col in USER_COLUMNS:
                if col not in row or row[col] is None:
                    continue
                value = str(row[col]).strip()
                if col == "status" and (value not in VALID_STATUSES or value in NOT_USER_SETTABLE):
                    continue
                if value != (job.get(col) or ""):
                    updates[col] = value
            for col, value in updates.items():
                self.db.execute(f"UPDATE jobs SET {col}=? WHERE job_id=?", (value, job["job_id"]))
            changed += bool(updates)
        self.db.commit()
        return changed

    def log_run(self, run: dict[str, Any]) -> None:
        self.db.execute(
            "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?)",
            (run.get("run_at") or _now(), json.dumps(run.get("sources", [])), int(run.get("found", 0)),
             int(run.get("new", 0)), int(run.get("qualified", 0)), int(run.get("prepared", 0)),
             run.get("skipped", ""), int(run.get("apollo_credits", 0)), run.get("notes", "")),
        )
        self.db.commit()

    def close(self) -> None:
        self.db.close()
