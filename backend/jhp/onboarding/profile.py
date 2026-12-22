"""Server-side validation of PUT /api/profile on top of the ProfileUpdate contract.

The contract already forbids unknown fields and keeps `version` and `base_cv_document_id` server-owned. This adds
what pydantic limits cannot say: tidy list items (no blanks, no duplicates, bounded length, no control characters,
no HTML), known template ids, sane rubric weights and salary range.
"""
from __future__ import annotations

import math
import re
from typing import Any

from pydantic import ValidationError

from contracts.models import ProfileUpdate
from jhp.onboarding.steps import PLAIN_TEXT

MAX_ITEM_CHARS = 100
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_FILTER_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
LIST_FIELDS = (
    "target_titles", "include_keywords", "exclude_keywords", "role_families", "target_locations", "languages",
    "excluded_companies",
)


class ProfileInvalid(ValueError):
    """The profile has problems; `errors` hold field names and fixed messages only, never submitted values."""

    def __init__(self, errors: list[dict[str, Any]]) -> None:
        super().__init__("invalid profile")
        self.errors = errors


def _clean_item(value: str) -> str | None:
    cleaned = " ".join(value.split())
    if not cleaned:
        return None
    if len(cleaned) > MAX_ITEM_CHARS or _CONTROL.search(cleaned):
        raise ValueError("item too long or contains control characters")
    PLAIN_TEXT.validate_python(cleaned)
    return cleaned


def _clean_list(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        cleaned = _clean_item(value)
        if cleaned is not None and cleaned.casefold() not in seen:
            seen.add(cleaned.casefold())
            out.append(cleaned)
    return out


def _text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if _CONTROL.search(cleaned):
        raise ValueError("control characters")
    PLAIN_TEXT.validate_python(cleaned)
    return cleaned or None


def normalise_profile(update: ProfileUpdate, known_template_ids: set[str]) -> ProfileUpdate:
    """Return a tidied copy of `update` or raise ProfileInvalid."""
    errors: list[dict[str, Any]] = []
    changes: dict[str, Any] = {}

    def attempt(field: str, fn, value):
        try:
            changes[field] = fn(value)
        except (ValueError, ValidationError):
            errors.append({"loc": [field], "msg": "invalid value"})

    for name in LIST_FIELDS:
        attempt(name, _clean_list, getattr(update, name))
    for name in ("headline", "summary", "visa"):
        attempt(name, _text, getattr(update, name))
    if update.template_id is not None and update.template_id not in known_template_ids:
        errors.append({"loc": ["template_id"], "msg": "unknown template"})
    bad_keys = [key for key in update.hard_filters if not _FILTER_KEY.match(key)]
    if bad_keys:
        errors.append({"loc": ["hard_filters"], "msg": "filter names must be lower_snake_case"})
    weights = update.rubric_weights
    if weights is not None and (
        any(not math.isfinite(w) or w < 0 for w in weights.values()) or sum(weights.values()) <= 0
    ):
        errors.append({"loc": ["rubric_weights"], "msg": "weights must be finite, not negative, and sum above zero"})
    pay = update.salary_expectation
    if pay is not None and pay.min is not None and pay.max is not None and pay.min > pay.max:
        errors.append({"loc": ["salary_expectation"], "msg": "minimum is above maximum"})
    if errors:
        raise ProfileInvalid(errors)
    return update.model_copy(update=changes)
