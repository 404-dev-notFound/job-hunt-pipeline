"""Does a posting say enough to be judged, and what to tell the user when it does not.

Many job boards list postings without their text. A posting is only evaluated when at least MIN_DESCRIPTION_CHARS of
description are stored; below that the pipeline fetches the posting's own page, and a posting whose text cannot be read
stays `Needs scoring` with the reason in its summary instead of being scored on its title.
"""
from __future__ import annotations

import json
import re

MIN_DESCRIPTION_CHARS = 300
NO_DESCRIPTION_FOUND = "no_description_found"
NEEDS_DESCRIPTION = "Needs description"  # the UI recognises the state by this prefix of fit_summary
REPORT_KEY = "description"  # postings.guard_report[REPORT_KEY] = {"status": "unavailable", "reason": <code>}
MAX_ROLE_WORDS = 12
MIN_POSTING_WORDS = 2

_WHY = (
    ("robots_disallowed", "the site does not allow automated reading"),
    ("robots_", "the site's rules for automated reading could not be checked"),
    ("upstream_http_404", "the posting page is gone"),
    ("upstream_http_410", "the posting page is gone"),
    ("upstream_http_", "the site refused the request"),
    ("upstream_", "the site did not answer"),
    ("different_page", "the link now leads to another page"),
    ("no_page", "the posting has no page to read"),
    (NO_DESCRIPTION_FOUND, "the page does not show the job text without a browser"),
)
_DEFAULT_WHY = "the posting page could not be read"
# Words a job text uses and a menu, a cookie notice or a login page does not (whole-page text only).
_POSTING_WORDS = re.compile(
    r"\b(responsibilit\w*|requirements?|qualifications?|experience|skills?|degree|duties|candidates?|you will|we are looking|about the role|"
    r"job (?:description|summary|purpose)|aufgaben|anforderungen|erfahrung|profil|missions?|exp[ée]rience|comp[ée]tences|requisitos|experiencia|"
    r"funciones|المسؤوليات|المتطلبات|المؤهلات|الخبرة|خبرة)\b", re.I)


class DescriptionMissing(Exception):
    """The posting has no usable description: it must not be evaluated."""


def has_description(text: str | None) -> bool:
    return len(text or "") >= MIN_DESCRIPTION_CHARS


def explain(reason: str | None) -> str:
    return next((why for code, why in _WHY if (reason or "").startswith(code)), _DEFAULT_WHY)


def unavailable_reason(guard_report: str | None) -> str | None:
    """The reason code recorded on a posting whose description could not be read."""
    try:
        note = json.loads(guard_report or "{}").get(REPORT_KEY)
        return str(note["reason"]) if isinstance(note, dict) and note.get("reason") else None
    except (ValueError, AttributeError):
        return None


def needs_description_summary(reason: str | None) -> str:
    """The text for jobs.fit_summary. Fixed sentences only: nothing from the posting or the site gets in here."""
    return (f"{NEEDS_DESCRIPTION}: {explain(reason)}. Not evaluated yet; any score shown comes from the title only. "
            "Open the posting, copy its text and paste it on this job's page to have it scored in the next run.")


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.casefold())


def same_role(role: str, title: str) -> bool:
    """At least half of the role's words are in the title: used to notice a link that now leads to another posting."""
    wanted = set(_words(role))
    return not wanted or 2 * len(wanted & set(_words(title))) >= len(wanted)


def text_from_whole_page(text: str, role: str) -> str | None:
    """The posting inside the visible text of a whole page: from the role's name on (menus come before it). None when the
    page does not name the role or does not read like a job text (home page, cookie wall, login page)."""
    words = _words(role)[:MAX_ROLE_WORDS]
    if not words:
        return None
    found = re.search(r"[\W_]+".join(map(re.escape, words)), text, re.I)
    if found is None:
        return None
    kept = text[found.start():].strip()
    vocabulary = {m.group(0).casefold() for m in _POSTING_WORDS.finditer(kept)}
    return kept if has_description(kept) and len(vocabulary) >= MIN_POSTING_WORDS else None
