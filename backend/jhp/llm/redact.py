"""Secret redaction for everything the LLM layer logs or raises (keys, bearer tokens)."""
from __future__ import annotations

import logging
import re

REDACTED = "[redacted]"
_KEY_PATTERNS = (
    re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(?i)(x-api-key|x-goog-api-key|api[_-]?key|authorization)(\W{1,4})[A-Za-z0-9._~+/=-]{8,}"),
)
# SDK and transport loggers that can echo request bodies or headers at DEBUG.
NOISY_LOGGERS = ("anthropic", "httpx", "httpx2", "httpcore", "httpcore2", "google_genai", "google", "urllib3", "asyncio")


def redact(text: str, known_secrets: tuple[str, ...] = ()) -> str:
    for secret in known_secrets:
        if secret:
            text = text.replace(secret, REDACTED)
    for pattern in _KEY_PATTERNS:
        text = pattern.sub(lambda m: m.group(1) + m.group(2) + REDACTED if m.lastindex == 2 else REDACTED, text)
    return text


class RedactingFilter(logging.Filter):
    """Masks key patterns in a record's message and drops its raw args."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = None
        return True


_installed = False


def harden_sdk_logging() -> None:
    """Pin SDK/transport loggers to WARNING and redact what still passes. Idempotent."""
    global _installed
    if _installed:
        return
    for name in NOISY_LOGGERS:
        logger = logging.getLogger(name)
        logger.setLevel(logging.WARNING)
        logger.addFilter(RedactingFilter())
    _installed = True
