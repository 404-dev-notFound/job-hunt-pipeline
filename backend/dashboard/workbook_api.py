"""Read the tracker workbook for the dashboard, and write the user's edits back into it.

The workbook stays the storage. Edits go into the visible user columns only, so the pipeline's
`sync` (which compares them with the hidden `_exported` sheet) picks them up like an edit made in Excel.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

import openpyxl

from excel_io import DROPDOWN_STATUSES, FOLLOW_UP_DAYS, USER_HEADERS

WORKBOOK_STEM = "Job_Applications_Tracker"
FILES_PREFIX = "/files/"
MAX_NOTES = 2000
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DATE_FIELDS = ("applied_date", "emailed_date", "linkedin_date")
EDITABLE = tuple(USER_HEADERS.values())
HEADER_FOR = {v: k for k, v in USER_HEADERS.items()}

JOB_FIELDS = {
    "Job ID": "job_id", "Found": "found", "Sources": "sources", "Company": "company", "Domain": "domain",
    "Role": "role", "Location": "location", "Work mode": "work_mode", "Visa note": "visa_note",
    "career-ops score": "score_career_ops", "ai-job-search score": "score_ai_job_search",
    "Score (1-5)": "score", "Fit summary": "fit_summary", "Gaps": "gaps", "Flags": "flags", "Status": "status",
    "LinkedIn contact": "linkedin_contact", "LinkedIn note": "linkedin_note", "Applied date": "applied_date",
    "Emailed date": "emailed_date", "LinkedIn date": "linkedin_date", "Notes": "notes",
}
JOB_LINKS = {"▶ Review & Go": "prep", "Apply link": "apply", "CV": "cv", "Open LinkedIn": "linkedin"}
BELOW_FIELDS = {"Job ID": "job_id", "Found": "found", "Sources": "sources", "Company": "company", "Role": "role",
                "Location": "location", "Score (1-5)": "score", "Gaps": "gaps", "Status": "status"}
CONTACT_FIELDS = {"Job ID": "job_id", "Company": "company", "Name": "name", "Title": "title", "Email": "email",
                  "LinkedIn": "linkedin", "Source": "source", "Credit used": "credit_used",
                  "Email subject": "email_subject", "Contacted date": "contacted_date"}
RUN_FIELDS = {"Run at": "run_at", "Sources": "sources", "Found": "found", "New": "new",
              "Qualified (4+)": "qualified", "Prepared": "prepared", "Skipped / problems": "skipped",
              "Apollo credits": "apollo_credits", "Notes": "notes"}


class EditError(ValueError):
    """The edit is invalid or targets a job that does not exist."""


class WorkbookLocked(RuntimeError):
    """Windows refused the write – Excel (or a run) has the workbook open."""


def find_workbook(root: Path) -> Path | None:
    root = Path(root)
    candidates = [p for p in root.glob(f"{WORKBOOK_STEM}*.xlsx") if not p.name.startswith("~$")]
    candidates = [p for p in candidates if p.name == f"{WORKBOOK_STEM}.xlsx" or "(updated " in p.name]
    return max(candidates, key=lambda p: p.stat().st_mtime) if candidates else None


def _text(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        return value.strip()
    return "" if value is None else value


def to_local_link(url: str | None, root: Path) -> str:
    """http(s) links pass through; file:// links inside applications/ become /files/...; anything else is dropped."""
    text = (url or "").strip()
    parsed = urlparse(text)
    if parsed.scheme in ("http", "https"):
        return text
    if parsed.scheme != "file":
        return ""
    target = Path(url2pathname(unquote(parsed.path))).resolve()
    base = (Path(root) / "applications").resolve()
    try:
        rel = target.relative_to(base)
    except ValueError:
        return ""
    return FILES_PREFIX + rel.as_posix()


def follow_up_due(applied: str) -> str:
    try:
        return (date.fromisoformat(str(applied)[:10]) + timedelta(days=FOLLOW_UP_DAYS)).isoformat()
    except ValueError:
        return ""


def _rows(ws) -> tuple[list[str], list[tuple]]:
    rows = list(ws.iter_rows())
    if not rows:
        return [], []
    header = [str(c.value) if c.value is not None else "" for c in rows[0]]
    return header, [r for r in rows[1:] if r and r[0].value]


def _record(header: list[str], row: tuple, mapping: dict[str, str]) -> dict[str, Any]:
    out = {}
    for i, name in enumerate(header):
        if name in mapping and i < len(row):
            out[mapping[name]] = _text(row[i].value)
    return out


def _job(header: list[str], row: tuple, root: Path) -> dict[str, Any]:
    job = _record(header, row, JOB_FIELDS)
    job["sources"] = [s for s in str(job.get("sources") or "").split(", ") if s]
    links, emails = {}, []
    for i, name in enumerate(header):
        cell = row[i] if i < len(row) else None
        target = cell.hyperlink.target if cell is not None and cell.hyperlink else ""
        if name in JOB_LINKS:
            links[JOB_LINKS[name]] = to_local_link(target, root)
        elif name in ("Email 1", "Email 2") and target:
            url = to_local_link(target, root)
            if url:
                emails.append({"label": str(_text(cell.value)), "url": url})
    job["links"], job["emails"] = links, emails
    job["follow_up_due"] = follow_up_due(job.get("applied_date") or "")
    return job


def _sheet(wb, name: str) -> Any:
    return wb[name] if name in wb.sheetnames else None


def load_data(root: Path) -> dict[str, Any]:
    root = Path(root)
    path = find_workbook(root)
    meta = {"workbook": str(path) if path else None, "statuses": list(DROPDOWN_STATUSES),
            "modified": path.stat().st_mtime if path else None, "loaded_at": datetime.now().isoformat()}
    data: dict[str, Any] = {"jobs": [], "below": [], "contacts": [], "runs": [], "meta": meta}
    if path is None:
        return data
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "copy.xlsx"
        shutil.copyfile(path, copy)
        wb = openpyxl.load_workbook(copy, data_only=True)
        if (ws := _sheet(wb, "Jobs")) is not None:
            header, rows = _rows(ws)
            data["jobs"] = [_job(header, r, root) for r in rows]
        for key, name, mapping in (("below", "Below threshold", BELOW_FIELDS),
                                   ("contacts", "Contacts", CONTACT_FIELDS), ("runs", "Run log", RUN_FIELDS)):
            if (ws := _sheet(wb, name)) is not None:
                header, rows = _rows(ws)
                data[key] = [_record(header, r, mapping) for r in rows]
        for job in data["below"]:
            job["sources"] = [s for s in str(job.get("sources") or "").split(", ") if s]
        wb.close()
    return data


def _validate(fields: dict[str, Any]) -> dict[str, str]:
    if not fields:
        raise EditError("nothing to save")
    clean: dict[str, str] = {}
    for key, value in fields.items():
        if key not in EDITABLE:
            raise EditError(f"field {key!r} cannot be edited")
        text = "" if value is None else str(value).strip()
        if key == "status" and text not in DROPDOWN_STATUSES:
            raise EditError(f"status must be one of {', '.join(DROPDOWN_STATUSES)}")
        if key in DATE_FIELDS and text:
            try:
                if not DATE_RE.match(text):
                    raise ValueError
                date.fromisoformat(text)
            except ValueError as exc:
                raise EditError(f"{key}: date must be YYYY-MM-DD") from exc
        if key == "notes" and len(text) > MAX_NOTES:
            raise EditError(f"notes must be at most {MAX_NOTES} characters")
        clean[key] = text
    return clean


def _find_row(wb, job_id: str) -> tuple[Any, list[str], tuple] | None:
    for name in ("Jobs", "Below threshold"):
        ws = _sheet(wb, name)
        if ws is None:
            continue
        header, rows = _rows(ws)
        for row in rows:
            if str(row[0].value) == job_id:
                return ws, header, row
    return None


def save_edit(root: Path, job_id: str, fields: dict[str, Any]) -> Path:
    clean = _validate(fields)
    path = find_workbook(Path(root))
    if path is None:
        raise EditError("tracker workbook not found")
    wb = openpyxl.load_workbook(path)
    found = _find_row(wb, job_id)
    if found is None:
        raise EditError(f"job {job_id} not found")
    ws, header, row = found
    for key, value in clean.items():
        head = HEADER_FOR[key]
        if head not in header:
            raise EditError(f"{head} cannot be changed on the {ws.title} sheet")
        row[header.index(head)].value = value or None
    if "applied_date" in clean and "Follow-up due" in header:
        row[header.index("Follow-up due")].value = follow_up_due(clean["applied_date"]) or None
    try:
        wb.save(path)
    except PermissionError as exc:
        raise WorkbookLocked(str(path)) from exc
    return path
