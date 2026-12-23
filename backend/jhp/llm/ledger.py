"""Persistence for the LLM layer: ai_usage ledger, llm_cache and the egress log (network_log).

Rows never hold prompt text, posting text or keys: the ledger stores counts, the cache stores validated
model output keyed by a hash, and network_log stores host-only rows. Import-light on purpose (SQLAlchemy and
contracts only) because the usage router in jhp.api reads the ledger.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from contracts import tables
from contracts.ports import Clock, LLMRequest
from sqlalchemy import Engine, delete, func, insert, select

CACHE_TTL = timedelta(days=30)
TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
COMPONENT = "worker"


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime(TS_FORMAT)


def day_start(now: datetime) -> str:
    return now.astimezone(timezone.utc).strftime("%Y-%m-%dT00:00:00Z")


def month_start(now: datetime) -> str:
    return now.astimezone(timezone.utc).strftime("%Y-%m-01T00:00:00Z")


class UsageLedger:
    """ai_usage: one row per provider call (including calls that failed after spending tokens)."""

    def __init__(self, engine: Engine, clock: Clock) -> None:
        self._engine = engine
        self._clock = clock

    def record(self, *, run_step_id: int | None, provider: str, model: str, tier: str, tokens_in: int,
               tokens_out: int, tokens_cached: int, est_cost_usd: float) -> None:
        row = {"ts": iso(self._clock.now()), "run_step_id": run_step_id, "provider": provider, "model": model,
               "tier": tier, "tokens_in": tokens_in, "tokens_out": tokens_out, "tokens_cached": tokens_cached,
               "est_cost_usd": est_cost_usd}
        with self._engine.begin() as conn:
            conn.execute(insert(tables.ai_usage), row)

    def totals_since(self, since_iso: str) -> tuple[float, int]:
        usage = tables.ai_usage
        query = select(
            func.coalesce(func.sum(usage.c.est_cost_usd), 0.0),
            func.coalesce(func.sum(usage.c.tokens_in + usage.c.tokens_out), 0),
        ).where(usage.c.ts >= since_iso)
        with self._engine.connect() as conn:
            usd, tokens = conn.execute(query).one()
        return float(usd), int(tokens)

    def calls_since(self, since_iso: str, provider: str) -> int:
        usage = tables.ai_usage
        query = select(func.count()).select_from(usage).where(usage.c.ts >= since_iso, usage.c.provider == provider)
        with self._engine.connect() as conn:
            return int(conn.execute(query).scalar_one())

    def calls_today(self, provider: str) -> int:
        return self.calls_since(day_start(self._clock.now()), provider)

    def today(self) -> tuple[float, int]:
        return self.totals_since(day_start(self._clock.now()))

    def month(self) -> tuple[float, int]:
        return self.totals_since(month_start(self._clock.now()))


def cache_key(provider: str, model: str, req: LLMRequest, schema_json: str) -> str:
    """Input hash + prompt version + model: any change to either misses the cache."""
    material: dict[str, Any] = {
        "provider": provider, "model": model, "tier": req.tier.value, "max_output_tokens": req.max_output_tokens,
        "prompt": req.prompt_name, "prompt_version": req.prompt_version,
        "output_model": req.output_model, "schema": hashlib.sha256(schema_json.encode()).hexdigest(),
        "system": req.system, "prefix_blocks": req.prefix_blocks, "untrusted_text": req.untrusted_text,
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


class CacheStore:
    """llm_cache: validated model output only; expired rows are ignored and replaced."""

    def __init__(self, engine: Engine, clock: Clock, ttl: timedelta = CACHE_TTL) -> None:
        self._engine = engine
        self._clock = clock
        self._ttl = ttl

    def get(self, key: str) -> dict[str, Any] | None:
        cache = tables.llm_cache
        query = select(cache.c.response).where(cache.c.cache_key == key, cache.c.expires_at > iso(self._clock.now()))
        with self._engine.connect() as conn:
            row = conn.execute(query).first()
        if row is None or row[0] is None:
            return None
        try:
            value = json.loads(row[0])
        except ValueError:
            return None
        return value if isinstance(value, dict) else None

    def put(self, key: str, value: dict[str, Any]) -> None:
        cache = tables.llm_cache
        expires = iso(self._clock.now() + self._ttl)
        with self._engine.begin() as conn:
            conn.execute(delete(cache).where(cache.c.cache_key == key))
            conn.execute(insert(cache), {"cache_key": key, "response": json.dumps(value), "expires_at": expires})

    def prune(self) -> int:
        cache = tables.llm_cache
        with self._engine.begin() as conn:
            return conn.execute(delete(cache).where(cache.c.expires_at <= iso(self._clock.now()))).rowcount


class SqlEgressLog:
    """network_log INSERTs for AI calls (host only; the owner is WP1, this is a column-level shared writer)."""

    def __init__(self, engine: Engine, clock: Clock) -> None:
        self._engine = engine
        self._clock = clock

    def record(self, host: str, purpose: str, status: str, nbytes: int | None) -> None:
        row = {"ts": iso(self._clock.now()), "component": COMPONENT, "host": host, "purpose": purpose,
               "status": status, "bytes": nbytes}
        with self._engine.begin() as conn:
            conn.execute(insert(tables.network_log), row)
