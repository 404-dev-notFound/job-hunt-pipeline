"""Shared scoring helpers: quote verification (the scores API row is contracts.models.JobScore)."""
from __future__ import annotations

import re
import unicodedata

MIN_QUOTE_CHARS = 8  # a model quote shorter than this never verifies anything (a common word is not evidence)


_TYPOGRAPHY = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u2032": "'", "\u201c": '"', "\u201d": '"', "\u201e": '"',
    "\u2033": '"', "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2015": "-", "\u2212": "-",
    "\u00a0": " ", "\u202f": " ", "\u2009": " ", "\u200a": " ", "\u00ad": None, "\u200b": None, "\u2026": "...",
})
_ELISION = re.compile(r"\.{3,}")


def fold_for_match(text: str) -> str:
    """Whitespace, case, Unicode form and typographic variants (curly quotes, en/em dashes, NBSP, ellipsis, soft
    hyphen) folded to plain ASCII punctuation, so a model that 'prettifies' a quote still verifies it."""
    folded = unicodedata.normalize("NFKC", text or "").translate(_TYPOGRAPHY)
    return re.sub(r"\s+", " ", folded).strip().casefold()


def quote_in(quote: str | None, haystack: str) -> bool:
    """True when `quote` occurs verbatim (after folding) in `haystack`. Fragments separated by an elision (`...` or
    the ellipsis character) must each occur, in order; every fragment must be at least MIN_QUOTE_CHARS long, so a
    short common word never verifies anything."""
    fragments = [f.strip(" ,;:-") for f in _ELISION.split(fold_for_match(quote or ""))]
    fragments = [f for f in fragments if f]
    if not fragments or any(len(f) < MIN_QUOTE_CHARS for f in fragments):
        return False
    folded_haystack = fold_for_match(haystack)
    pos = 0
    for fragment in fragments:
        found = folded_haystack.find(fragment, pos)
        if found == -1:
            return False
        pos = found + len(fragment)
    return True
