"""Structured JSON logs for the worker. Secrets never reach a log line: values are redacted, sensitive field
names are dropped, and exceptions are logged by class name only (no message, no traceback)."""
from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime, timezone

from jhp.core.redaction import RedactingFormatter
from jhp.pipeline.redact import redact

_STANDARD = frozenset(logging.LogRecord("x", 0, "", 0, "", (), None).__dict__) | {"message", "asctime"}
_SENSITIVE = ("key", "token", "secret", "password", "cookie", "authorization", "cv", "description", "body", "text", "prompt")
MAX_FIELD = 500
LEVELS = {"debug": logging.DEBUG, "info": logging.INFO, "warning": logging.WARNING, "error": logging.ERROR}


def _is_sensitive(name: str) -> bool:
    lowered = name.lower()
    return any(part in lowered for part in _SENSITIVE)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "level": record.levelname.lower(), "logger": record.name, "msg": redact(record.getMessage(), MAX_FIELD),
        }
        for key, value in record.__dict__.items():
            if key in _STANDARD or key.startswith("_") or _is_sensitive(key):
                continue
            out[key] = value if isinstance(value, (int, float, bool)) or value is None else redact(str(value), MAX_FIELD)
        if record.exc_info and record.exc_info[0] is not None:
            out["exc"] = record.exc_info[0].__name__
        return json.dumps(out, ensure_ascii=True)


def configure_logging(level_name: str | None = None) -> None:
    level = LEVELS.get((level_name or os.environ.get("JHP_LOG_LEVEL", "info")).lower(), logging.INFO)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(RedactingFormatter(JsonFormatter()))  # also masks every registered secret value
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # request lines would carry URLs
