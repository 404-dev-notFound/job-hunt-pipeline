"""Untrusted text handling: posting text is data, wrapped and never placed in the system prompt.

The wrapper carries a per-request random id (`<untrusted_posting id="...">`), so text that forges a closing tag,
even with look-alike characters, cannot end the region: only the closing tag with that id does. Forged tags are
also escaped, which keeps the region unambiguous for a human reading the prompt.
"""
from __future__ import annotations

import re
import secrets
import unicodedata

TAG_NAME = "untrusted_posting"
UNTRUSTED_OPEN = f"<{TAG_NAME}"
NONCE_BYTES = 8

# Unicode tag characters (invisible ASCII smuggling), zero-width and bidi controls, BOM, line/paragraph
# separators, and C0/C1 controls other than tab and newline.
_INVISIBLE = re.compile(
    "(?![\t\n])"
    "[\U000e0000-\U000e007f"
    "\u200b-\u200f\u2028-\u202e\u2060-\u2064\u2066-\u2069\ufeff\u00ad\u061c\u180e"
    "\x00-\x1f\x7f-\x9f]"
)
# Latin letters of the tag name and the Cyrillic/Greek/other letters that render the same.
_HOMOGLYPHS = {"u": "\u03c5\u057d", "n": "\u0578", "t": "\u0442\u03c4", "r": "\u0433", "s": "\u0455",
               "e": "\u0435", "d": "\u0501", "p": "\u0440\u03c1", "o": "\u043e\u03bf", "i": "\u0456\u03b9",
               "g": "\u0261", "a": "\u0430\u03b1"}
_ANGLES = "<\u2039\u3008\u27e8\u2329\u276c\u276e\u2a7b\ufe64"
_SLASHES = "/\u2044\u2215\u29f8\uff0f"


def _name_pattern() -> str:
    parts = []
    for ch in TAG_NAME.replace("_", ""):
        parts.append(f"[{ch}{ch.upper()}{_HOMOGLYPHS.get(ch, '')}]")
    return r"[\s_\-\u2010-\u2015]*".join(parts)


# Any attempt to open or close the wrapper from inside the text, however it is spaced, cased or spelled. One character
# class between bracket and name (not `\s*/?\s*`), so a run of spaces is read once.
_WRAPPER_TAG = re.compile(rf"[{_ANGLES}]([\s\\{_SLASHES}]*){_name_pattern()}", re.IGNORECASE)


def strip_invisible(text: str) -> str:
    """NFKC-normalise (folds look-alike angle brackets) and drop invisible and control characters."""
    return _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))


def _escape_tags(text: str) -> str:
    def escaped(m: re.Match[str]) -> str:
        slash = next((c for c in m.group(1) if c in _SLASHES), "")
        return f"&lt;{slash}{TAG_NAME.replace('_', '-')}"

    return _WRAPPER_TAG.sub(escaped, text)


def sanitize_trusted(text: str) -> str:
    """Clean a value that goes into a trusted (system/prefix) block: invisible characters stripped and the
    wrapper tag neutralised, so trusted text cannot open or close the untrusted region."""
    return _escape_tags(strip_invisible(text))


def new_nonce() -> str:
    return secrets.token_hex(NONCE_BYTES)


def open_tag(nonce: str) -> str:
    return f'{UNTRUSTED_OPEN} id="{nonce}">'


def close_tag(nonce: str) -> str:
    return f"</{TAG_NAME} id=\"{nonce}\">"


def wrap_untrusted(text: str, nonce: str) -> str:
    """Return the text inside the id-tagged wrapper; the text cannot forge the closing tag."""
    return f"{open_tag(nonce)}\n{_escape_tags(strip_invisible(text))}\n{close_tag(nonce)}"
