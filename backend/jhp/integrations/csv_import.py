"""CSV import (T0): one posting per row, bounded in bytes, rows and field size; every cell is data."""
from __future__ import annotations

import csv
import io
from datetime import datetime, timezone

from contracts.models import NormalizedPosting
from jhp.integrations.postings import PostingError, build_posting
from jhp.integrations.textutil import html_to_text

MAX_CSV_BYTES = 2 * 1024 * 1024
MAX_ROWS = 500
MAX_ERRORS = 50
SOURCE_LABEL = "CSV import"

_ALIASES = {
    "title": ("title", "job title", "job_title", "role", "position"),
    "company": ("company", "employer", "organisation", "organization"),
    "url": ("url", "link", "job url", "job_url", "posting url"),
    "location": ("location", "city"),
    "description": ("description", "summary", "details"),
    "apply_url": ("apply_url", "apply url", "apply link"),
    "posted": ("posted", "posted_at", "date", "date posted"),
    "workplace": ("workplace", "work_mode", "work mode"),
    "salary": ("salary", "compensation", "pay"),
}
_REQUIRED = ("title", "company", "url")
_WORKPLACE = {"remote": "remote", "hybrid": "hybrid", "onsite": "onsite", "on-site": "onsite", "on site": "onsite"}


def _column_map(header: list[str]) -> dict[str, int]:
    normalised = [h.strip().lower() for h in header]
    mapping = {}
    for field, names in _ALIASES.items():
        for name in names:
            if name in normalised:
                mapping[field] = normalised.index(name)
                break
    return mapping


def _date(value: str) -> datetime | None:
    try:
        return datetime.strptime(value.strip()[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _error(row_number: int, message: str) -> str:
    return f"row {row_number}: {message}"[:200]


def parse_csv(data: bytes) -> tuple[list[NormalizedPosting], list[str]]:
    """Return (postings, errors). Raises ValueError only when the file as a whole is unacceptable."""
    if len(data) > MAX_CSV_BYTES:
        raise ValueError("file too large")
    text = data.decode("utf-8-sig", errors="replace")
    sample = text[:4096]
    delimiter = ";" if sample.count(";") > sample.count(",") else ","
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    try:
        header = next(reader)
    except (StopIteration, csv.Error):
        return [], ["file has no header row"]
    columns = _column_map(header)
    missing = [name for name in _REQUIRED if name not in columns]
    if missing:
        return [], ["missing required columns: " + ", ".join(missing)]

    postings: list[NormalizedPosting] = []
    errors: list[str] = []
    row_number = 1
    while True:
        row_number += 1
        try:
            row = next(reader)
        except StopIteration:
            break
        except csv.Error:
            errors.append(_error(row_number, "unreadable row"))
            continue
        if not any(cell.strip() for cell in row):
            continue
        if len(postings) >= MAX_ROWS:
            errors.append(_error(row_number, f"row limit of {MAX_ROWS} reached; remaining rows skipped"))
            break

        def cell(field: str, row: list[str] = row) -> str:
            index = columns.get(field)
            return row[index] if index is not None and index < len(row) else ""

        try:
            postings.append(build_posting(
                origin="import", source_label=SOURCE_LABEL, title=cell("title"), company=cell("company"), url=cell("url"),
                description=html_to_text(cell("description")), apply_url=cell("apply_url") or None,
                location=html_to_text(cell("location"), max_chars=200) or None,
                workplace=_WORKPLACE.get(cell("workplace").strip().lower()), posted_at=_date(cell("posted")),
                salary_text=cell("salary") or None,
            ))
        except PostingError as error:
            if len(errors) < MAX_ERRORS:
                errors.append(_error(row_number, str(error)))
    return postings, errors[:MAX_ERRORS]
