"""Untrusted text handling: posting text is data, wrapped and never placed in the system prompt."""
from __future__ import annotations

import re
import unicodedata

UNTRUSTED_OPEN = "<untrusted_posting>"
UNTRUSTED_CLOSE = "</untrusted_posting>"

# Unicode tag characters (invisible ASCII smuggling), zero-width and bidi controls, BOM, line/paragraph
# separators, and C0/C1 controls other than tab and newline.
_INVISIBLE = re.compile(
    "[\U000e0000-\U000e007f"
    "\u200b-\u200f\u2028-\u202e\u2060-\u2064\u2066-\u2069\ufeff\u00ad\u061c\u180e"
    "\x00-\x08\x0b-\x1f\x7f-\x9f]"
)
# Any attempt to open or close the wrapper from inside the text, however it is spaced or cased.
_WRAPPER_TAG = re.compile(r"<\s*(/?)\s*untrusted[\s_-]*posting", re.IGNORECASE)


def strip_invisible(text: str) -> str:
    """NFKC-normalise (folds look-alike angle brackets) and drop invisible and control characters."""
    return _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))


def sanitize_trusted(text: str) -> str:
    """Clean a value that goes into a trusted (system/prefix) block: invisible characters stripped and the
    wrapper tag neutralised, so trusted text cannot open or close the untrusted region."""
    return _WRAPPER_TAG.sub(lambda m: f"&lt;{m.group(1)}untrusted-posting", strip_invisible(text))


def wrap_untrusted(text: str) -> str:
    """Return the text inside the untrusted wrapper; the text cannot forge the closing tag."""
    cleaned = strip_invisible(text)
    cleaned = _WRAPPER_TAG.sub(lambda m: f"&lt;{m.group(1)}untrusted-posting", cleaned)
    return f"{UNTRUSTED_OPEN}\n{cleaned}\n{UNTRUSTED_CLOSE}"
