"""A readable tracker workbook for the export (jobs and contacts). Export only; nothing is ever read back.

Derived from the legacy tracker's excel_io (same author). Cell text comes from scraped postings, so
anything a spreadsheet could execute (leading = + - @, tab, CR) is neutralised with a leading apostrophe.
"""
from __future__ import annotations

import io
from collections.abc import Iterable, Sequence
from typing import Any

from openpyxl import Workbook

FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")
MAX_CELL_CHARS = 32000


def safe_cell(value: Any) -> Any:
    if isinstance(value, str):
        text = value[:MAX_CELL_CHARS]
        return "'" + text if text.startswith(FORMULA_STARTS) else text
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
