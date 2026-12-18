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
    r"([\"']?\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&}\]]+)"
)


def redact(text: str) -> str:
    """Return `text` with credential shapes and secret-looking key=value pairs masked."""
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
_UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")


def install_global_redaction() -> None:
    """Redact every log record of every logger, whatever handlers a framework (uvicorn) installs later.

    Message and arguments are redacted when the record is created (record factory); tracebacks are redacted
    when any formatter renders them (Formatter.formatException/formatStack). Idempotent.
    """
    global _INSTALLED
    if _INSTALLED:
        return
    _INSTALLED = True
    factory = logging.getLogRecordFactory()

    def redacting_factory(*args, **kwargs) -> logging.LogRecord:
        record = factory(*args, **kwargs)
        record.msg = redact(record.getMessage())
        record.args = None
        return record

    logging.setLogRecordFactory(redacting_factory)
    original_exception, original_stack = logging.Formatter.formatException, logging.Formatter.formatStack

    def format_exception(self, ei) -> str:
        return redact(original_exception(self, ei))

    def format_stack(self, stack_info) -> str:
        return redact(original_stack(self, stack_info))

    logging.Formatter.formatException = format_exception
    logging.Formatter.formatStack = format_stack


def configure_logging(level: str = "info") -> None:
    """Root logging with redaction everywhere: global hooks plus the filter on root and uvicorn handlers. Idempotent."""
    install_global_redaction()
    root = logging.getLogger()
    root.setLevel(level.upper())
    if not root.handlers:
        root.addHandler(logging.StreamHandler())
    for logger in (root, *(logging.getLogger(name) for name in _UVICORN_LOGGERS)):
        if not any(isinstance(f, RedactingFilter) for f in logger.filters):
            logger.addFilter(RedactingFilter())
        for handler in logger.handlers:
            if not any(isinstance(f, RedactingFilter) for f in handler.filters):
                handler.addFilter(RedactingFilter())
