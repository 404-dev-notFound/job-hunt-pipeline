"""What POST /api/sources/custom accepts as a source entry (pure: nothing is resolved or fetched).

The scanner has the real SSRF guard and checks every address it dials. This check refuses an entry that could never pass
it (plain http, credentials, another port, an IP address, an intranet or cloud-metadata name) when it is saved, so the
user learns it at once and the stored row never names such a target.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from jhp.integrations.urls import clean_https_url

MAX_DEPTH = 8
URL_KEYS = frozenset({"url", "api", "careers_url", "template"})
HOST_KEYS = frozenset({"eightfold_host"})
# The scanner's list (scanner/lib/ip-guard.mjs) beyond the names clean_https_url already refuses.
INTERNAL_SUFFIXES = (".lan", ".home.arpa", ".localdomain", ".corp", ".intranet")
_LOOKS_LIKE_URL = re.compile(r"\s*(?:(?:[a-z][a-z0-9+.-]*:)?//|(?:javascript|data|file):)", re.I)
_PLACEHOLDER = re.compile(r"\{[^{}]*\}")  # json_api templates: https://www.example.com/job/{slug}


def _strings(entry: dict[str, Any]) -> Iterator[tuple[str, str]]:
    """(nearest key, text) of every string in the entry. Raises ValueError when it is nested too deeply."""
    stack: list[tuple[str, Any, int]] = [("", entry, 0)]
    while stack:
        key, value, depth = stack.pop()
        if depth > MAX_DEPTH:
            raise ValueError("nested too deeply")
        if isinstance(value, str):
            yield key, value
        elif isinstance(value, dict):
            stack.extend((str(k), v, depth + 1) for k, v in value.items())
        elif isinstance(value, list):
            stack.extend((key, v, depth + 1) for v in value)


def _is_public_https(url: str) -> bool:
    cleaned = clean_https_url(_PLACEHOLDER.sub("x", url))
    if cleaned is None:
        return False
    return not cleaned.split("/")[2].endswith(INTERNAL_SUFFIXES)


def entry_problem(entry: dict[str, Any]) -> str | None:
    """Why this entry cannot be saved, or None. The message names the field, never its value."""
    try:
        for key, text in _strings(entry):
            if key in HOST_KEYS:
                allowed = "/" not in text and _is_public_https(f"https://{text}/")
            elif key in URL_KEYS or _LOOKS_LIKE_URL.match(text):
                allowed = _is_public_https(text)
            else:
                continue
            if not allowed:
                return f"entry field '{key[:40]}' must be a public https address"
    except ValueError:
        return "entry is nested too deeply"
    return None
