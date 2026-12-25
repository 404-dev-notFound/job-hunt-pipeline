"""Log redaction: no key, token, cookie or refresh token ever reaches a log line (LFD 6.2).

`redact()` masks known credential shapes and `key=value` pairs whose key names a secret.
`RedactingFilter` applies it to every stdlib logging record (message, args and exception text).
"""
from __future__ import annotations

import json
import logging
import re
import threading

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

# Token COUNTS look like `token` keys. Exact names with a plain number only: any other value under such a key is masked.
_COUNTER_KEYS = frozenset({"tokens_in", "tokens_out", "tokens_cached", "input_tokens", "output_tokens", "max_output_tokens",
                           "tokens_per_run", "tokens_per_day"})
_COUNT = re.compile(r"\d{1,12}")

# Plaintext values the process has handled (API keys without a recognisable prefix, OAuth secrets, the access
# token). Memory only, cleared by a wipe. Values shorter than MIN_SECRET_LENGTH are not tracked: masking every
# occurrence of a short string would shred ordinary log text. Pinned values (everything the SecretStore handles and
# the access token) are never evicted; the rest (integration config strings) are bounded and the oldest is evicted.
MIN_SECRET_LENGTH = 8
MAX_KNOWN_SECRETS = 256
MAX_PINNED_SECRETS = 1024
_known_secrets: dict[str, bool] = {}  # value -> pinned
_known_pattern: re.Pattern[str] | None = None  # replaced whole, never changed in place: `redact` reads it without the lock
_registry_lock = threading.Lock()


def _spellings(value: str) -> set[str]:
    """The value as typed and as it appears inside a JSON string (`"`, `\\`, control and non-ASCII characters escaped)."""
    return {value, json.dumps(value)[1:-1], json.dumps(value, ensure_ascii=False)[1:-1]}


def _rebuild() -> None:
    """Call with the lock held."""
    global _known_pattern
    spellings = {s for value in _known_secrets for s in _spellings(value)}
    _known_pattern = re.compile("|".join(re.escape(s) for s in sorted(spellings, key=len, reverse=True))) if spellings else None


def register_secret(value: str, pinned: bool = False) -> None:
    if len(value) < MIN_SECRET_LENGTH:
        return
    with _registry_lock:
        if value in _known_secrets:
            _known_secrets[value] = pinned or _known_secrets[value]
            return
        unpinned = [v for v, is_pinned in _known_secrets.items() if not is_pinned]
        if not pinned and len(unpinned) >= MAX_KNOWN_SECRETS:
            del _known_secrets[unpinned[0]]
        elif pinned and len(_known_secrets) - len(unpinned) >= MAX_PINNED_SECRETS:
            return
        _known_secrets[value] = pinned
        _rebuild()


def forget_all_secrets() -> None:
    with _registry_lock:
        _known_secrets.clear()
        _rebuild()


def _mask_pair(match: re.Match[str]) -> str:
    if match.group(1).lower() in _COUNTER_KEYS and _COUNT.fullmatch(match.group(3)):
        return match.group(0)
    return f"{match.group(1)}{match.group(2)}{MASK}"


def redact(text: str) -> str:
    """Return `text` with credential shapes, registered plaintext secrets and secret-looking key=value pairs masked."""
    known = _known_pattern  # one read: another thread may replace or clear it between two
    if known is not None:
        text = known.sub(MASK, text)
    result = _HEADER_LINE.sub(lambda m: f"{m.group(1)}: {MASK}", text)
    for pattern in _PATTERNS:
        result = pattern.sub(lambda m: f"{m.group(1)} {MASK}" if m.lastindex else MASK, result)
    return _KEY_VALUE.sub(_mask_pair, result)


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


class RedactingFormatter(logging.Formatter):
    """Wrap any formatter (for example the worker's JSON formatter, which overrides `format` completely and so is not
    covered by the global hook) so its final line also passes through `redact`, registry included.

        handler.setFormatter(RedactingFormatter(JsonFormatter()))   # WP11 wires this in jhp/worker/logsetup.py
    """

    def __init__(self, inner: logging.Formatter) -> None:
        super().__init__()
        self._inner = inner

    def format(self, record: logging.LogRecord) -> str:
        return redact(self._inner.format(record))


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
