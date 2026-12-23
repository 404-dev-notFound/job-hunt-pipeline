"""Spreadsheet-safe cell text for any CSV/XLSX export (for the export owner, WP1/WP11).

A cell whose text starts with `=`, `+`, `-`, `@`, a tab or a carriage return is read as a formula by Excel,
LibreOffice and Google Sheets (CSV injection). Postings, contacts and notes are third-party text, so every string
that reaches a sheet must go through `escape_cell`: it prefixes a single quote, which spreadsheets show as nothing
and which keeps the cell text. Non-string values (numbers, dates, None) are returned unchanged.

The importers in this package already strip these prefixes from titles, companies, locations and salary text on
the way IN; this helper protects the way OUT, including free text such as descriptions and notes.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

_TRIGGERS = ("=", "+", "-", "@", "\t", "\r", "\n")


def escape_cell(value: Any) -> Any:
    if not isinstance(value, str) or not value:
        return value
    probe = value.lstrip(" ")  # a leading space before "=" does not stop Excel from parsing a formula in some locales
    if probe.startswith(_TRIGGERS) or value.startswith(_TRIGGERS):
        return "'" + value
    return value


def escape_row(row: Iterable[Any]) -> list[Any]:
    return [escape_cell(cell) for cell in row]
