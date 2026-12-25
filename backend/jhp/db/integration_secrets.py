"""Keep secret-looking values of `integrations.config` out of exports and logs.

WP9 may keep OAuth tokens, PKCE verifiers and history ids in integrations.config. The export carries only an
allowlist of keys that are known to be harmless; the redaction registry learns every other string value stored
under a secret-looking key, so a later log line that contains it is masked.
"""
from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy import Engine, select

from contracts import tables
from contracts.models import INTEGRATION_NAMES
from jhp.core.redaction import redact, register_secret
from jhp.db.engine import read_connection

# `integrations` also holds WP9's internal rows. They are never exported, never reachable through the generic
# /api/integrations/{name} endpoints (those accept only INTEGRATION_NAMES; the guard 404s anything else), and every
# secret-looking key (token, secret, verifier, state, code, ...) of theirs is registered for redaction.
PUBLIC_INTEGRATION_NAMES: frozenset[str] = frozenset(INTEGRATION_NAMES)
INTERNAL_INTEGRATION_ROWS: frozenset[str] = frozenset({
    "gmail_oauth", "gmail_state", "ingest_token_meta", "wall_state", "apollo_state", "profile_filter"})


def is_public_integration(name: str) -> bool:
    return name in PUBLIC_INTEGRATION_NAMES


SAFE_CONFIG_KEYS = frozenset({
    "name", "enabled", "sender_allowlist", "credits_per_run", "credits_per_day", "max_per_company",
    "t0", "t1", "t2", "t3", "t4", "history_id", "last_sync", "last_sync_at", "label",
})
_SECRETISH = re.compile(r"(?i)(token|secret|verifier|password|passphrase|refresh|api[_-]?key|authorization|cookie|code|state|"
                        r"credential|feed|url)")
MAX_DEPTH = 6


def safe_config(raw: str | None) -> dict[str, Any]:
    """The allowlisted part of an integration's config JSON (anything unparsable or unknown is dropped)."""
    try:
        parsed = json.loads(raw or "{}")
    except ValueError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {k: v for k, v in parsed.items() if k in SAFE_CONFIG_KEYS and isinstance(v, (str, int, float, bool, list, type(None)))
            and not (isinstance(v, list) and not all(isinstance(x, (str, int, float, bool)) for x in v))}


def safe_error(text: str | None) -> str | None:
    return redact(text)[:200] if text else text


# Values that are states, enums or timestamps, not secrets ('rate_limited', 'ok', '2026-12-01T09:00:00Z'): masking
# them would shred ordinary log lines.
_NOT_SECRET_LOOKING = re.compile(r"[a-z][a-z_ -]{0,40}|\d{4}-\d{2}-\d{2}[T ][0-9:.+Z-]*|\d{1,12}")


def _walk(value: Any, key: str, depth: int) -> None:
    if depth > MAX_DEPTH:
        return
    if isinstance(value, dict):
        for child_key, child in value.items():
            _walk(child, str(child_key), depth + 1)
    elif isinstance(value, list):
        for child in value:
            _walk(child, key, depth + 1)
    elif isinstance(value, str) and _SECRETISH.search(key) and not _NOT_SECRET_LOOKING.fullmatch(value):
        register_secret(value)


def register_integration_secrets(engine: Engine) -> int:
    """Register every string stored under a secret-looking key of any integration config. Call again after WP9 writes."""
    before = 0
    with read_connection(engine) as conn:
        rows = conn.execute(select(tables.integrations.c.name, tables.integrations.c.config)).all()
    for (_name, raw) in rows:
        try:
            _walk(json.loads(raw or "{}"), "", 0)
            before += 1
        except ValueError:
            continue
    return before
