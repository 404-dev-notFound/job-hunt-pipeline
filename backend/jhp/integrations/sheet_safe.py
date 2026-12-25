"""Spreadsheet-safe cell text for any CSV/XLSX export (used by `jhp.export.workbook`).

A cell whose text starts with `=`, `+`, `-`, `@`, a tab or a line break can be read as a formula by Excel, LibreOffice
and Google Sheets (CSV injection). Postings, contacts and notes are third-party text, so every string that reaches a
sheet must go through `escape_cell`: it prefixes a single quote, which marks the cell as text and keeps its content.
Non-string values (numbers, dates, None) are returned unchanged.

What counts is the first character a reader would see: importers trim spaces, invisible characters and an enclosing
double quote, and some locales and input methods treat full-width forms (U+FF1D for `=`) like the ASCII character. The
check therefore looks through those, and compares after Unicode compatibility folding (NFKC).

The importers in this package already strip these prefixes from titles, companies, locations and salary text on
the way IN; this helper protects the way OUT, including free text such as descriptions and notes.
"""
from __future__ import annotations

import unicodedata
from collections.abc import Iterable
from typing import Any

_FORMULA_STARTS = ("=", "+", "-", "@", "\u2212")  # U+2212 MINUS SIGN has no NFKC mapping to "-"
_CONTROL_STARTS = ("\t", "\r", "\n")
_INVISIBLE_CATEGORIES = frozenset({"Cc", "Cf", "Zs", "Zl", "Zp", "Mn", "Me"})  # Mn, Me: marks with nothing to sit on
_BLANK_LETTERS = frozenset("\u115f\u1160\u2800\u3164\uffa0")  # drawn as nothing although they are letters or symbols


def _is_skipped(char: str) -> bool:
    return (char.isspace() or unicodedata.category(char) in _INVISIBLE_CATEGORIES or char in _BLANK_LETTERS
            or unicodedata.normalize("NFKC", char) == '"')


def _starts_like_a_formula(text: str) -> bool:
    if text.startswith(_CONTROL_STARTS):
        return True
    first = next((char for char in text if not _is_skipped(char)), "")
    return unicodedata.normalize("NFKC", first).startswith(_FORMULA_STARTS)


def escape_cell(value: Any) -> Any:
    if isinstance(value, str) and _starts_like_a_formula(value):
        return "'" + value
    return value


def escape_row(row: Iterable[Any]) -> list[Any]:
    return [escape_cell(cell) for cell in row]
