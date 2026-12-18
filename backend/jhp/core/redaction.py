"""Log redaction: no key, token, cookie or refresh token ever reaches a log line (LFD 6.2).

`redact()` masks known credential shapes and `key=value` pairs whose key names a secret.
`RedactingFilter` applies it to every stdlib logging record (message, args and exception text).
"""
from __future__ import annotations

import logging
import re

MASK = "[REDACTED]"

_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"ya29\.[0-9A-Za-z_\-]{10,}"),
    re.compile(r"1//[0-9A-Za-z_\-]{20,}"),  # Google refresh tokens
    re.compile(r"jhp_(?:it|at)_[A-Za-z0-9_\-]{10,}"),  # ingest and access tokens
    re.compile(r"GOCSPX-[0-9A-Za-z_\-]{10,}"),  # Google OAuth client secrets
    re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=\-]{8,}"),
)
_HEADER_LINE = re.compile(r"(?i)\b(authorization|proxy-authorization|cookie|set-cookie|x-api-key|x-access-token|x-scanner-token)\s*[:=]\s*[^\r\n]+")
_KEY_VALUE = re.compile(
    r"(?i)\b([\w.-]*(?:api[_-]?key|secret|password|passphrase|refresh[_-]?token|access[_-]?token|client[_-]?secret|token)[\w.-]*)"
    r"([\"']?\s*[:=]\s*)(\[REDACTED\]|\"[^\"]*\"|'[^']*'|[^\s,;&}\]]+)"
)


# Plaintext values the process has handled (API keys without a recognisable prefix, OAuth secrets, the access
# token). Memory only, bounded, cleared by a wipe. Values shorter than MIN_SECRET_LENGTH are not tracked: masking
# every occurrence of a short string would shred ordinary log text.
MIN_SECRET_LENGTH = 8
MAX_KNOWN_SECRETS = 256
_known_secrets: dict[str, None] = {}
_known_pattern: re.Pattern[str] | None = None


def register_secret(value: str) -> None:
    global _known_pattern
    if len(value) < MIN_SECRET_LENGTH or value in _known_secrets:
        return
    if len(_known_secrets) >= MAX_KNOWN_SECRETS:
        _known_secrets.pop(next(iter(_known_secrets)))
    _known_secrets[value] = None
    _known_pattern = re.compile("|".join(re.escape(v) for v in sorted(_known_secrets, key=len, reverse=True)))


def forget_all_secrets() -> None:
    global _known_pattern
    _known_secrets.clear()
    _known_pattern = None


def redact(text: str) -> str:
    """Return `text` with credential shapes, registered plaintext secrets and secret-looking key=value pairs masked."""
    if _known_pattern is not None:
        text = _known_pattern.sub(MASK, text)
    result = _HEADER_LINE.sub(lambda m: f"{m.group(1)}: {MASK}", text)
    for pattern in _PATTERNS:
        result = pattern.sub(lambda m: f"{m.group(1)} {MASK}" if m.lastindex else MASK, result)
    return _KEY_VALUE.sub(lambda m: f"{m.group(1)}{m.group(2)}{MASK}", result)


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = None
        if record.exc_info and record.exc_info[1] is not None:
            record.exc_text = redact(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = redact(record.exc_text)
        return True


_INSTALLED = False


def install_global_redaction() -> None:
    """Redact everything any log formatter renders, whatever handlers a framework (uvicorn) installs later.

    `logging.Formatter.format` (the base of every stdlib and uvicorn formatter) is wrapped once, so the final
    line, including arguments, tracebacks and stack info, is masked before any handler writes it. Record
    attributes are left alone: uvicorn re-formats `color_message` from `args`. Idempotent.
    """
    global _INSTALLED
    if _INSTALLED:
        return
    _INSTALLED = True
    original_format = logging.Formatter.format

    def format_redacted(self, record: logging.LogRecord) -> str:
        return redact(original_format(self, record))

    logging.Formatter.format = format_redacted


def configure_logging(level: str = "info") -> None:
    """Root logging with redaction: the global formatter hook plus the filter on the root handlers. Idempotent."""
    install_global_redaction()
    root = logging.getLogger()
    root.setLevel(level.upper())
    if not root.handlers:
        root.addHandler(logging.StreamHandler())
    for handler in root.handlers:
        if not any(isinstance(f, RedactingFilter) for f in handler.filters):
            handler.addFilter(RedactingFilter())
