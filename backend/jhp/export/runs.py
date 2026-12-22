"""Is a pipeline run active? (reads `runs`, which WP6 owns; used to refuse a wipe underneath a run)."""
from __future__ import annotations

from sqlalchemy import Engine, func, select

from contracts import tables
from jhp.db.engine import read_connection

ACTIVE_STATUSES = ("queued", "running")


def active_run_count(engine: Engine) -> int:
    with read_connection(engine) as conn:
        return conn.execute(select(func.count()).select_from(tables.runs).where(
            tables.runs.c.status.in_(ACTIVE_STATUSES))).scalar_one()
