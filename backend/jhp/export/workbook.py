"""A readable tracker workbook for the export (jobs and contacts). Export only; nothing is ever read back.

Derived from the legacy tracker's excel_io (same author). Cell text comes from scraped postings, so
anything a spreadsheet could execute is neutralised with a leading apostrophe (`jhp.integrations.sheet_safe`), and
control characters that XLSX cannot hold are dropped (one of them would otherwise make the whole export fail).
"""
from __future__ import annotations

import io
from collections.abc import Iterable, Sequence
from typing import Any

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

from jhp.integrations.sheet_safe import escape_cell

MAX_CELL_CHARS = 32000


def safe_cell(value: Any) -> Any:
    if isinstance(value, str):
        return escape_cell(ILLEGAL_CHARACTERS_RE.sub("", value)[:MAX_CELL_CHARS])
    if isinstance(value, bytes):
        return "<binary>"
    return value


def build_workbook(sheets: dict[str, tuple[Sequence[str], Iterable[Sequence[Any]]]]) -> bytes:
    book = Workbook()
    book.remove(book.active)
    for title, (headers, rows) in sheets.items():
        sheet = book.create_sheet(title[:31])
        sheet.append([safe_cell(h) for h in headers])
        for row in rows:
            sheet.append([safe_cell(cell) for cell in row])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
