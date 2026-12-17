"""Guards for request-driven file access and response headers of the local dashboard server.

Every file the server reads because of a request path goes through `safe_join`, and every response
header value goes through `header_value`. Content types come from a fixed table, never from the
requested name.
"""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import unquote

# Characters that never appear in a legitimate dashboard file path: NUL, Windows separators,
# drive letters / alternate data streams, and other control characters (incl. CR/LF).
_FORBIDDEN = frozenset({"\\", ":"} | {chr(code) for code in range(32)} | {"\x7f"})
_HEADER_FORBIDDEN = ("\r", "\n", "\x00")
DEFAULT_CONTENT_TYPE = "application/octet-stream"
CONTENT_TYPES = (
    (".html", "text/html; charset=utf-8"),
    (".htm", "text/html; charset=utf-8"),
    (".js", "text/javascript; charset=utf-8"),
    (".css", "text/css; charset=utf-8"),
    (".json", "application/json"),
    (".md", "text/markdown; charset=utf-8"),
    (".txt", "text/plain; charset=utf-8"),
    (".tex", "application/x-tex"),
    (".pdf", "application/pdf"),
    (".png", "image/png"),
    (".jpg", "image/jpeg"),
    (".jpeg", "image/jpeg"),
    (".gif", "image/gif"),
    (".svg", "image/svg+xml"),
    (".ico", "image/vnd.microsoft.icon"),
    (".woff2", "font/woff2"),
    (".docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
)


def _clean_relative(rel: str) -> list[str] | None:
    """Percent-decode a URL path remainder once; return its segments, or None if it is not a plain relative path."""
    decoded = unquote(rel)
    if not decoded or decoded.startswith("/") or any(ch in _FORBIDDEN for ch in decoded):
        return None
    parts = decoded.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    return parts


def safe_join(base: Path | str, rel: str) -> Path | None:
    """Return the existing regular file `rel` under `base`, or None.

    Rejects absolute paths, drive letters, backslashes, `.`/`..` segments, NUL and other control
    characters, and anything whose real path (after resolving symlinks) is not strictly inside the
    real path of `base`.
    """
    parts = _clean_relative(rel)
    if parts is None:
        return None
    root = os.path.realpath(base)
    prefix = root if root.endswith(os.sep) else root + os.sep
    candidate = os.path.realpath(os.path.join(root, *parts))
    if not candidate.startswith(prefix):
        return None
    if not os.path.isfile(candidate):
        return None
    return Path(candidate)


def header_value(value: object) -> str:
    """A response header value as text; raises ValueError if it could split the response."""
    text = str(value)
    if any(ch in text for ch in _HEADER_FORBIDDEN):
        raise ValueError("header value contains CR, LF or NUL")
    return text


def content_type_for(name: str) -> str:
    """Content-Type for a file name, chosen from a fixed table (the name itself never reaches the header)."""
    lowered = name.lower()
    if any(ch in _FORBIDDEN for ch in lowered):
        return DEFAULT_CONTENT_TYPE
    for suffix, ctype in CONTENT_TYPES:
        if lowered.endswith(suffix):
            return ctype
    return DEFAULT_CONTENT_TYPE
