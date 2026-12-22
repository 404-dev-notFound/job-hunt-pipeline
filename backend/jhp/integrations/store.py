"""Database access for WP9, limited to what the write-path contract allows.

- `integrations` and `ingest_tokens`/`source_events` are WP9's own tables (direct writes);
- `inbox` and `tasks`, `network_log`, `event_log` are INSERT-only with the column lists of
  contracts.tables.SHARED_WRITERS;
- every statement is parameterised through SQLAlchemy Core; nothing here builds SQL from input.

All writers take an Engine, so tests run on a real SQLite file and WP11 passes the app engine.
"""
from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Engine, delete, insert, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from contracts import tables
from contracts.models import NormalizedPosting, inbox_payload_json
from contracts.ports import Clock
from jhp.db.engine import write_transaction


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text: str | None) -> datetime | None:
    if not text:
        return None
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


@dataclass(frozen=True)
class IntegrationRow:
    name: str
    config: dict[str, Any]
    status: str | None
    last_ok_at: str | None
    last_error: str | None


class IntegrationsStore:
    """Rows of `integrations`: public configs (alerts, gmail) plus internal rows (gmail_state, gmail_oauth, ...)."""

    def __init__(self, engine: Engine, clock: Clock | None = None) -> None:
        self._engine = engine
        self._clock = clock or SystemClock()

    def get(self, name: str) -> IntegrationRow | None:
        with self._engine.connect() as conn:
            row = conn.execute(select(tables.integrations).where(tables.integrations.c.name == name)).first()
        if row is None:
            return None
        return IntegrationRow(row.name, json.loads(row.config or "{}"), row.status, row.last_ok_at, row.last_error)

    def put(self, name: str, config: dict[str, Any], status: str | None = None, ok: bool = False,
            error: str | None = None) -> None:
        values = {"config": json.dumps(config, sort_keys=True), "status": status, "last_error": error}
        if ok:
            values["last_ok_at"] = iso(self._clock.now())
        stmt = sqlite_insert(tables.integrations).values(name=name, **values)
        stmt = stmt.on_conflict_do_update(index_elements=["name"], set_=values)
        with write_transaction(self._engine) as conn:
            conn.execute(stmt)

    def delete(self, name: str) -> None:
        with write_transaction(self._engine) as conn:
            conn.execute(delete(tables.integrations).where(tables.integrations.c.name == name))

    def update_atomic(self, name: str, mutate: Callable[[dict[str, Any]], dict[str, Any]], status: str = "internal",
                      attempts: int = 100) -> dict[str, Any]:
        """Read-modify-write of one row as a compare-and-swap: concurrent workers never lose each other's update.

        `mutate` gets the current config and returns the new one (it may raise to refuse, and may run more than once,
        so it must be a pure function of its argument). The write only lands if the row still holds the text that
        was read; otherwise the loop retries.
        """
        for attempt in range(attempts):
            try:
                with write_transaction(self._engine) as conn:  # BEGIN IMMEDIATE: the lock is taken before the read
                    row = conn.execute(select(tables.integrations.c.config).where(tables.integrations.c.name == name)).first()
                    old_text = row[0] if row else None
                    new_config = mutate(json.loads(old_text) if old_text else {})
                    new_text = json.dumps(new_config, sort_keys=True)
                    if row is None:
                        stmt = sqlite_insert(tables.integrations).values(name=name, config=new_text, status=status).on_conflict_do_nothing()
                        won = conn.execute(stmt).rowcount == 1
                    else:
                        won = conn.execute(update(tables.integrations).where(
                            tables.integrations.c.name == name, tables.integrations.c.config == old_text).values(config=new_text)).rowcount == 1
            except OperationalError:
                time.sleep(0.01 * (1 + attempt % 10))  # "database is locked" beyond busy_timeout: try again
                continue
            if won:
                return new_config
            time.sleep(0.002 * (1 + attempt % 5))
        raise RuntimeError(f"could not update {name} (too much contention)")


class InboxWriter:
    """INSERT-only writer of `inbox` (columns client_id, origin, source_id, payload, received_at)."""

    def __init__(self, engine: Engine, clock: Clock | None = None) -> None:
        self._engine = engine
        self._clock = clock or SystemClock()

    def add(self, posting: NormalizedPosting, client_id: str) -> bool:
        """Queue one posting. False when `client_id` was already queued (idempotent re-delivery)."""
        stmt = sqlite_insert(tables.inbox).values(
            client_id=client_id, origin=posting.origin, source_id=posting.source_id,
            payload=inbox_payload_json(posting), received_at=iso(self._clock.now()),
        ).on_conflict_do_nothing(index_elements=["client_id"])
        with write_transaction(self._engine) as conn:
            return conn.execute(stmt).rowcount == 1


    def inbox_id(self, client_id: str) -> int | None:
        with self._engine.connect() as conn:
            row = conn.execute(select(tables.inbox.c.id).where(tables.inbox.c.client_id == client_id)).first()
        return int(row[0]) if row else None


class TaskQueue:
    """INSERT-only writer of `tasks` (kind, payload, created_at); WP6 runs them."""

    def __init__(self, engine: Engine, clock: Clock | None = None) -> None:
        self._engine = engine
        self._clock = clock or SystemClock()

    def enqueue(self, kind: str, payload: dict[str, Any]) -> int:
        stmt = insert(tables.tasks).values(kind=kind, payload=json.dumps(payload), created_at=iso(self._clock.now()))
        with write_transaction(self._engine) as conn:
            return int(conn.execute(stmt).inserted_primary_key[0])


class NetworkLog:
    """INSERT-only writer of `network_log`: host only, never a path or query."""

    def __init__(self, engine: Engine, clock: Clock | None = None) -> None:
        self._engine = engine
        self._clock = clock or SystemClock()

    def add(self, purpose: str, host: str, status: str, nbytes: int) -> None:
        stmt = insert(tables.network_log).values(
            ts=iso(self._clock.now()), component="worker", host=host, purpose=purpose, status=status[:40],
            bytes=max(0, nbytes),
        )
        with write_transaction(self._engine) as conn:
            conn.execute(stmt)


class EventLog:
    """INSERT-only audit trail; callers never pass secrets, tokens or posting text."""

    def __init__(self, engine: Engine, clock: Clock | None = None) -> None:
        self._engine = engine
        self._clock = clock or SystemClock()

    def add(self, action: str, object_type: str, object_id: str, meta: dict[str, Any] | None = None) -> None:
        stmt = insert(tables.event_log).values(
            ts=iso(self._clock.now()), action=action, object_type=object_type, object_id=object_id,
            meta=json.dumps(meta) if meta is not None else None,
        )
        with write_transaction(self._engine) as conn:
            conn.execute(stmt)
