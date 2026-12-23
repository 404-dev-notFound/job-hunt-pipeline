"""Build contracts.models.NormalizedPosting values from loosely structured source data.

Every WP9 source (RSS, Gmail, .eml, CSV, paste, fetched URL) funnels through `build_posting`, so the caps,
control-character stripping, spreadsheet-formula neutralising and https-only rules live in one place.
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Literal

from pydantic import ValidationError

from contracts.models import ListingIdentity, NormalizedPosting, PostingOrigin, Salary
from jhp.integrations.textutil import clean_text, defang_markup
from jhp.integrations.urls import clean_https_url

MAX_DESCRIPTION = 60000
_FORMULA_PREFIX = "=+-@\t\r"


class PostingError(ValueError):
    """The source row cannot become a posting; the message is safe to show (no row content beyond field names)."""


def clean_field(value: str | None, max_chars: int) -> str:
    """One-line data field: invisible characters removed, spaces collapsed, spreadsheet formula prefixes dropped."""
    text = " ".join(clean_text(value or "").split())
    text = defang_markup(text)
    while text and text[0] in _FORMULA_PREFIX:
        text = text[1:].lstrip()
    return text[:max_chars].strip()


def build_posting(
    *,
    origin: PostingOrigin,
    source_label: str,
    title: str | None,
    company: str | None,
    url: str | None,
    description: str = "",
    apply_url: str | None = None,
    location: str | None = None,
    workplace: Literal["remote", "hybrid", "onsite"] | None = None,
    posted_at: datetime | None = None,
    listing_identity: ListingIdentity | None = None,
    salary_text: str | None = None,
) -> NormalizedPosting:
    clean_title = clean_field(title, 300)
    clean_company = clean_field(company, 200)
    if not clean_title:
        raise PostingError("title is missing")
    if not clean_company:
        raise PostingError("company is missing")
    clean_url = clean_https_url(url)
    if clean_url is None:
        raise PostingError("url is not a public https URL")
    clean_apply = clean_https_url(apply_url) if apply_url else None
    salary_clean = clean_field(salary_text, 200)
    try:
        return NormalizedPosting(
            origin=origin,
            source_id=None,
            source_label=clean_field(source_label, 80) or origin,
            title=clean_title,
            company=clean_company,
            url=clean_url,
            apply_url=clean_apply,
            location=clean_field(location, 200) or None,
            workplace=workplace,
            posted_at=posted_at,
            closes_at=None,
            listing_identity=listing_identity,
            salary=Salary(text=salary_clean) if salary_clean else None,
            description_text=clean_text(description)[:MAX_DESCRIPTION],
            trust=None,
        )
    except ValidationError as error:
        raise PostingError("posting failed validation: " + ", ".join(str(e["loc"][-1]) for e in error.errors())) from error


def client_id_for(origin: str, url: str) -> str:
    """Deterministic inbox.client_id so re-polling the same alert never queues a posting twice."""
    return f"{origin}:{hashlib.sha256(url.encode('utf-8')).hexdigest()[:32]}"
