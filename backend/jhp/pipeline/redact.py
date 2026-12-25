"""Scrub text before it reaches run_steps, logs or events: keys, bearer tokens and cookies never persist."""
from __future__ import annotations

import re

from jhp.core.redaction import redact as mask_known

_PATTERNS = (
    re.compile(r"sk-ant-[A-Za-z0-9_-]{6,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"jhp_it_[A-Za-z0-9_-]{10,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(?i)\b(x-scanner-token|authorization|cookie|set-cookie)\s*[:=]\s*[^\s,;]+"),
    re.compile(r"(?i)\b(api[_-]?key|token|secret|password|refresh[_-]?token)\s*[:=]\s*[^\s,;]+"),
    re.compile(r"\b[0-9a-f]{64}\b"),
)
MAX_DETAIL = 300


def redact(text: str, limit: int = MAX_DETAIL) -> str:
    """Mask first (registered secret values and known shapes), cut last: a cut secret would no longer be recognised."""
    out = mask_known(text)
    for pattern in _PATTERNS:
        out = pattern.sub("[redacted]", out)
    return out[:limit]


def error_detail(exc: BaseException) -> str:
    """Class name plus a redacted, truncated message: enough to debug, never a secret or posting text dump."""
    return redact(f"{type(exc).__name__}: {exc}")
