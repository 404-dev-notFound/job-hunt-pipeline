"""Housekeeping: prune caches and old events, nightly consistent backup (VACUUM INTO, newest 7 kept).

Pruning is deliberately narrow: only postings no job references and not seen for 90 days (plus their sightings),
expired llm_cache rows, and this module's own SSE events. Job rows and every user-visible text (jobs, notes,
contacts, documents) are never deleted here.
"""
from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import Engine, delete, select

from contracts import tables
from jhp.db.engine import write_transaction
from jhp.pipeline.clock import to_iso
from jhp.pipeline.events import DbEventSink

log = logging.getLogger("jhp.worker")
POSTING_RETENTION_DAYS = 90
EVENT_RETENTION_DAYS = 7
BACKUPS_KEPT = 7
_BACKUP_NAME = re.compile(r"^app-\d{8}\.sqlite$")


class Maintenance:
    def __init__(self, engine: Engine, now: Callable[[], datetime], data_dir: Path) -> None:
        self.engine, self._now, self.data_dir = engine, now, Path(data_dir)

    def prune(self) -> dict[str, int]:
        now = self._now()
        cutoff = to_iso(now - timedelta(days=POSTING_RETENTION_DAYS))
        p, j = tables.postings, tables.jobs
        with write_transaction(self.engine) as conn:
            stale = [r.id for r in conn.execute(select(p.c.id).where(
                p.c.last_seen_at < cutoff, p.c.id.notin_(select(j.c.posting_id).where(j.c.posting_id.is_not(None)))))]
            for start in range(0, len(stale), 500):
                chunk = stale[start:start + 500]
                conn.execute(delete(tables.posting_sightings).where(tables.posting_sightings.c.posting_id.in_(chunk)))
                conn.execute(delete(p).where(p.c.id.in_(chunk)))
            cache = conn.execute(delete(tables.llm_cache).where(tables.llm_cache.c.expires_at < to_iso(now))).rowcount
        events = DbEventSink(self.engine, self._now).prune(now, EVENT_RETENTION_DAYS)
        return {"postings": len(stale), "llm_cache": cache, "events": events}

    def backup(self) -> Path | None:
        """One backup per UTC day; returns the new file or None when today's already exists."""
        folder = self.data_dir / "backups"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"app-{self._now().strftime('%Y%m%d')}.sqlite"
        if target.exists():
            return None
        partial = target.with_suffix(".partial")
        partial.unlink(missing_ok=True)
        # A backup holds everything the database does: owner-only from the start (VACUUM INTO accepts an empty file).
        os.close(os.open(partial, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        # VACUUM cannot run inside a transaction and WP1's engine always opens one: use the raw driver connection (idle,
        # autocommit), the way the privacy wipe does.
        raw = self.engine.raw_connection()
        try:
            raw.driver_connection.execute("VACUUM INTO ?", (str(partial),))
        finally:
            raw.close()
        partial.replace(target)
        for old in sorted(p for p in folder.iterdir() if _BACKUP_NAME.match(p.name))[:-BACKUPS_KEPT]:
            old.unlink()
        return target
