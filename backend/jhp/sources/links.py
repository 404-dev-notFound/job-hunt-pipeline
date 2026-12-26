"""The address of a source's careers page, for a person to open in a browser. The app itself never fetches it from here."""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

from pydantic import TypeAdapter, ValidationError

from contracts.models import HttpsUrl

# Public board pages of the providers whose entry holds a board name instead of an address.
BOARD_PAGES = {
    "ashby": "https://jobs.ashbyhq.com/{slug}",
    "greenhouse": "https://job-boards.greenhouse.io/{slug}",
    "lever": "https://jobs.lever.co/{slug}",
    "pinpoint": "https://{slug}.pinpointhq.com/",
    "recruitee": "https://{slug}.recruitee.com/",
    "smartrecruiters": "https://careers.smartrecruiters.com/{slug}",
    "teamtailor": "https://{slug}.teamtailor.com/jobs",
    "workable": "https://apply.workable.com/{slug}/",
}
EVIDENCE_URL = re.compile(r"https://[^\s<>\"'|]+")
_https_url: TypeAdapter[Any] = TypeAdapter(HttpsUrl)


def _checked(value: object) -> str | None:
    """Only a plain https address becomes a link: a custom entry or a seed note may hold anything."""
    if not isinstance(value, str):
        return None
    try:
        return str(_https_url.validate_python(value))
    except ValidationError:
        return None


def careers_url(provider: str | None, entry: Mapping[str, Any], evidence: str | None) -> str | None:
    """The page given in the entry, else the provider's public board, else the first address in the seed's note."""
    given = _checked(entry.get("careers_url"))
    if given:
        return given
    slug, page = entry.get("slug"), BOARD_PAGES.get(provider or "")
    if page and isinstance(slug, str) and slug:
        board = _checked(page.format(slug=quote(slug, safe="")))
        if board:
            return board
    found = EVIDENCE_URL.search(evidence or "")
    return _checked(found.group().rstrip(".,;:)")) if found else None
