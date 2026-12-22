"""SQLAlchemy engine for WP6 processes (worker and the fallback in api_deps): contract pragmas on every connection.

WP1 owns `jhp.db`; this is the minimal engine WP6 needs until WP1's session factory is wired in.
"""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import Engine, create_engine, event

from contracts.tables import SQLITE_PRAGMAS


def make_engine(path: Path) -> Engine:
    engine = create_engine(f"sqlite:///{path.as_posix()}")

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        for pragma in SQLITE_PRAGMAS:
            cursor.execute(pragma)
        cursor.close()

    return engine
