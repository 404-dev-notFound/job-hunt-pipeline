"""Write the tracker workbook from the store, and read the user's edits back."""

from __future__ import annotations

import shutil
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from launch_page import gmail_compose_url, safe_http_url
from store import Store

FOLLOW_UP_DAYS = 7
EXPORTED_SHEET = "_exported"  # hidden: the user-column values each row was written with
USER_SHEETS = ("Jobs", "Below threshold")
DROPDOWN_STATUSES = ("Queued", "Ready to review", "Applied", "Skipped", "Interview", "Rejected", "Offer")
JOB_COLUMNS = [
    "Job ID", "Found", "Sources", "Company", "Domain", "Role", "Location", "Work mode", "Visa note",
    "career-ops score", "ai-job-search score", "Score (1-5)", "Fit summary", "Gaps", "Flags", "Status",
    "▶ Review & Go", "Apply link", "CV", "LinkedIn contact", "LinkedIn note", "Open LinkedIn",
    "Email 1", "Email 2", "Applied date", "Emailed date", "LinkedIn date", "Follow-up due", "Notes",
]
USER_HEADERS = {"Status": "status", "Notes": "notes", "Applied date": "applied_date",
                "Emailed date": "emailed_date", "LinkedIn date": "linkedin_date"}
STATUS_FILL = {
    "Queued": "DDEBF7", "Ready to review": "FFF2CC", "Applied": "E2EFDA", "Interview": "A9D08E",
    "Offer": "FFD966", "Rejected": "E7E6E6", "Skipped": "E7E6E6", "Needs scoring": "FCE4D6",
}
HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
LINK_FONT = Font(color="0563C1", underline="single")
WIDE = {"Fit summary": 50, "Gaps": 40, "LinkedIn note": 40, "Role": 30, "Company": 22, "Notes": 30}
HOW_TO = [
    "How to use this tracker",
    "",
    "Easiest: double-click 'Job Dashboard' on your Desktop (http://127.0.0.1:8765). It reads and saves this file.",
    "",
    "1. Open the Jobs sheet. Rows in yellow are 'Ready to review'.",
    "2. Click ▶ Review & Go on a row. It opens a page with the application link, your tailored CV,",
    "   the LinkedIn profile + note (Copy note), and Compose email buttons (open Gmail as the sender configured in JHP_CONTACT_EMAIL).",
    "3. Submit the application, press Send on each email, send the LinkedIn request yourself.",
    "4. Back here, set Status (dropdown) and fill Applied / Emailed / LinkedIn dates. Save the file.",
    "5. The next run reads your changes. Applied jobs are never prepared again, from any source.",
    "",
    "Always edit Job_Applications_Tracker.xlsx itself. If it was open during a run, the run writes",
    "'Job_Applications_Tracker (updated HH-MM).xlsx' next to it - close Excel and the next run updates the main file.",
    "Below threshold: everything scored under 4, kept so it is never scored again.",
    "Run log: what each run searched, found, prepared and skipped.",
]


def _file_url(path: str) -> str:
    return Path(path).resolve().as_uri()


def _follow_up(applied: str) -> str:
    try:
        return (date.fromisoformat(applied[:10]) + timedelta(days=FOLLOW_UP_DAYS)).isoformat()
    except (TypeError, ValueError):
        return ""


def _email_link(contact: dict[str, Any] | None) -> tuple[str, str]:
    if not contact or not contact.get("email"):
        return "", ""
    url = gmail_compose_url(contact["email"], contact.get("email_subject") or "", contact.get("email_body") or "")
    url = url or gmail_compose_url(contact["email"], contact.get("email_subject") or "", None) or ""
    return f"✉ {contact.get('name') or contact['email']}", url


def _job_row(job: dict[str, Any], contacts: list[dict[str, Any]]) -> list[tuple[Any, str]]:
    """Return (value, hyperlink) pairs in JOB_COLUMNS order."""
    folder = job.get("folder") or ""
    launch = str(Path(folder) / "launch.html") if folder else ""
    flags = "; ".join(x for x in (
        "possible duplicate" if job.get("possible_duplicate") else "",
        job["cv_flag"] if job.get("cv_flag") and job["cv_flag"] != "tailored" else "",
    ) if x)
    e1, e2 = (_email_link(contacts[i] if i < len(contacts) else None) for i in range(2))
    apply_url = safe_http_url(job.get("apply_url")) or safe_http_url(job.get("url"))
    profile = safe_http_url(job.get("linkedin_url"))
    contact = " – ".join(x for x in (job.get("linkedin_name"), job.get("linkedin_title")) if x)
    return [
        (job["job_id"], ""), ((job.get("first_seen") or "")[:10], ""), (", ".join(job["sources"]), ""),
        (job["company"], ""), (job.get("domain"), ""), (job["role"], ""), (job.get("location"), ""),
        (job.get("work_mode"), ""), (job.get("visa_note"), ""), (job.get("score_career_ops"), ""),
        (job.get("score_ai_job_search"), ""), (job.get("score"), ""), (job.get("fit_summary"), ""),
        (job.get("gaps"), ""), (flags, ""), (job["status"], ""),
        ("▶ Review & Go" if launch else "", _file_url(launch) if launch else ""),
        ("Apply" if apply_url else "", apply_url),
        ("CV" if job.get("cv_path") else "", _file_url(job["cv_path"]) if job.get("cv_path") else ""),
        (contact, ""), (job.get("linkedin_note"), ""),
        ("Open LinkedIn" if profile else "", profile),
        e1, e2, (job.get("applied_date"), ""), (job.get("emailed_date"), ""), (job.get("linkedin_date"), ""),
        (_follow_up(job.get("applied_date") or ""), ""), (job.get("notes"), ""),
    ]


def _write_table(ws, columns: list[str], rows: list[list[tuple[Any, str]]],
                 fill_for: Callable[[list[tuple[Any, str]]], str | None] = lambda r: None) -> None:
    ws.append(columns)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    for r, row in enumerate(rows, start=2):
        colour = fill_for(row)
        for c, (value, link) in enumerate(row, start=1):
            cell = ws.cell(row=r, column=c, value=None if value == "" else value)
            if link:
                cell.hyperlink = link
                cell.font = LINK_FONT
            if colour:
                cell.fill = PatternFill("solid", fgColor=colour)
    for c, name in enumerate(columns, start=1):
        ws.column_dimensions[get_column_letter(c)].width = WIDE.get(name, max(12, len(name) + 2))
    ws.freeze_panes = "B2"
    if rows:
        ws.auto_filter.ref = ws.dimensions


def _plain(values: list[Any]) -> list[tuple[Any, str]]:
    return [(v, "") for v in values]


def _build(store: Store) -> openpyxl.Workbook:
    jobs = store.all_jobs()
    contacts = store.contacts()
    by_job: dict[str, list[dict[str, Any]]] = {}
    for c in contacts:
        by_job.setdefault(c["job_id"], []).append(c)
    status_idx = JOB_COLUMNS.index("Status")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Jobs"
    main = [j for j in jobs if j["status"] != "Below threshold"]
    main.sort(key=lambda j: (j["status"] != "Ready to review", -(j.get("score") or 0), j["job_id"]))
    _write_table(ws, JOB_COLUMNS, [_job_row(j, by_job.get(j["job_id"], [])) for j in main],
                 lambda row: STATUS_FILL.get(row[status_idx][0]))
    dv = DataValidation(type="list", formula1='"' + ",".join(DROPDOWN_STATUSES) + '"', allow_blank=False)
    ws.add_data_validation(dv)
    dv.add(f"{get_column_letter(status_idx + 1)}2:{get_column_letter(status_idx + 1)}5000")

    _write_table(wb.create_sheet("Contacts"),
                 ["Job ID", "Company", "Name", "Title", "Email", "LinkedIn", "Source", "Credit used",
                  "Email subject", "Contacted date"],
                 [_plain([c["job_id"], c["company"], c["name"], c["title"], c["email"], c["linkedin_url"],
                          c["source"], c["credit_used"], c["email_subject"], c["contacted_date"]]) for c in contacts])
    below = [j for j in jobs if j["status"] == "Below threshold"]
    _write_table(wb.create_sheet("Below threshold"),
                 ["Job ID", "Found", "Sources", "Company", "Role", "Location", "Score (1-5)", "Gaps", "Link", "Status"],
                 [[(j["job_id"], ""), ((j.get("first_seen") or "")[:10], ""), (", ".join(j["sources"]), ""),
                   (j["company"], ""), (j["role"], ""), (j.get("location"), ""), (j.get("score"), ""),
                   (j.get("gaps"), ""), ("Open" if safe_http_url(j.get("url")) else "", safe_http_url(j.get("url"))),
                   (j["status"], "")]
                  for j in below])
    _write_table(wb.create_sheet("Run log"),
                 ["Run at", "Sources", "Found", "New", "Qualified (4+)", "Prepared", "Skipped / problems",
                  "Apollo credits", "Notes"],
                 [_plain([r["run_at"], r["sources"], r["found"], r["new"], r["qualified"], r["prepared"],
                          r["skipped"], r["apollo_credits"], r["notes"]]) for r in store.runs()])
    exported = wb.create_sheet(EXPORTED_SHEET)
    exported.append(["Job ID", *USER_HEADERS])
    for j in jobs:
        exported.append([j["job_id"], *[j.get(key) or None for key in USER_HEADERS.values()]])
    exported.sheet_state = "hidden"
    how = wb.create_sheet("How to use")
    for line in HOW_TO:
        how.append([line])
    how["A1"].font = Font(bold=True, size=14)
    how.column_dimensions["A"].width = 120
    return wb


def export_workbook(store: Store, path: str) -> str:
    wb = _build(store)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        wb.save(str(target))
    except PermissionError:
        return _save_fallback(wb, target)
    for old in target.parent.glob(f"{target.stem} (updated *).xlsx"):
        try:
            old.unlink()
        except OSError:
            pass
    return str(target)


def _save_fallback(wb: openpyxl.Workbook, target: Path) -> str:
    stamp = f"{datetime.now():%H-%M-%S}"
    for n in range(1, 100):
        suffix = "" if n == 1 else f" {n}"
        candidate = target.with_name(f"{target.stem} (updated {stamp}{suffix}).xlsx")
        if candidate.exists():
            continue
        try:
            wb.save(str(candidate))
            return str(candidate)
        except PermissionError:
            continue
    raise PermissionError(f"could not write {target} or any fallback copy")


def _cell_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()


def _sheet_rows(wb: Any, name: str) -> list[dict[str, Any]]:
    if name not in wb.sheetnames:
        return []
    rows = wb[name].iter_rows(values_only=True)
    header = [str(h) if h is not None else "" for h in next(rows, ())]
    if "Job ID" not in header:
        return []
    out = []
    for row in rows:
        record = {h: (row[i] if i < len(row) else None) for i, h in enumerate(header)}
        if record.get("Job ID"):
            out.append(record)
    return out


def read_user_edits(path: str) -> list[dict[str, Any]]:
    """Return only the cells the user actually changed, compared with what this same file was written with."""
    src = Path(path)
    if not src.exists():
        return []
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "copy.xlsx"
        shutil.copyfile(src, copy)
        wb = openpyxl.load_workbook(copy, read_only=True, data_only=True)
        written = {str(r["Job ID"]): r for r in _sheet_rows(wb, EXPORTED_SHEET)}
        edits: list[dict[str, Any]] = []
        for name in USER_SHEETS:
            for row in _sheet_rows(wb, name):
                job_id = str(row["Job ID"])
                if job_id not in written:
                    continue
                edit: dict[str, Any] = {"job_id": job_id}
                for head, key in USER_HEADERS.items():
                    if head not in row:
                        continue
                    now, before = _cell_text(row[head]), _cell_text(written[job_id].get(head))
                    if now and now != before:
                        edit[key] = now
                if len(edit) > 1:
                    edits.append(edit)
        wb.close()
    return edits


def read_all_user_edits(main_path: str) -> list[dict[str, Any]]:
    """Edits from the main workbook and every dated fallback copy, oldest file first (newest wins)."""
    main = Path(main_path)
    files = [f for f in main.parent.glob(f"{main.stem} (updated *).xlsx")]
    if main.exists():
        files.append(main)
    edits: list[dict[str, Any]] = []
    for f in sorted(files, key=lambda f: f.stat().st_mtime):
        edits.extend(read_user_edits(str(f)))
    return edits
