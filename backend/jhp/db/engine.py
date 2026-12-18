"""SQLite engine: WAL, foreign keys, busy timeout on every connection (contract A2).

`create_db_engine` builds the SQLAlchemy engine used by every repository. Connections run in
driver autocommit mode and SQLAlchemy emits BEGIN itself, so transaction boundaries are exact:
reads use a deferred BEGIN, writes use `write_transaction` (BEGIN IMMEDIATE) so two processes
(api, worker) never deadlock on a read-to-write lock upgrade; busy_timeout covers contention.
`connect()` / `database_path()` stay as thin sqlite3 helpers for scripts and the scaffold tests.
"""
from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Connection, Engine, create_engine, event

from contracts.tables import SQLITE_PRAGMAS

DEFAULT_DATA_DIR = "/var/lib/jhp"
DB_FILENAME = "app.sqlite"
PRAGMAS = SQLITE_PRAGMAS
IMMEDIATE_OPTION = "jhp_immediate"


def database_path(data_dir: str | os.PathLike[str] | None = None) -> Path:
    base = Path(data_dir if data_dir is not None else os.environ.get("JHP_DATA_DIR", DEFAULT_DATA_DIR))
    return base / DB_FILENAME


def connect(path: str | os.PathLike[str] | None = None) -> sqlite3.Connection:
    connection = sqlite3.connect(Path(path) if path is not None else database_path())
    for pragma in PRAGMAS:
        connection.execute(pragma)
    return connection


def create_db_engine(path: str | os.PathLike[str]) -> Engine:
    """An engine on `path` with the A2 pragmas on every connection and explicit BEGIN control."""
    engine = create_engine(
        f"sqlite:///{Path(path).as_posix()}", connect_args={"timeout": 5.0},
        hide_parameters=True,  # bound values hold CV text and secrets: never in exception text
    )

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection, _record):
        dbapi_connection.isolation_level = None
        cursor = dbapi_connection.cursor()
        # busy_timeout first so the journal-mode switch of a brand-new file also waits for a concurrent starter.
        for pragma in sorted(PRAGMAS, key=lambda p: not p.startswith("PRAGMA busy_timeout")):
            _execute_with_retry(cursor, pragma)
        cursor.close()

    @event.listens_for(engine, "begin")
    def _on_begin(conn: Connection):
        immediate = conn.get_execution_options().get(IMMEDIATE_OPTION, False)
        conn.exec_driver_sql("BEGIN IMMEDIATE" if immediate else "BEGIN")

    return engine


def _execute_with_retry(cursor: sqlite3.Cursor, statement: str, attempts: int = 100) -> None:
    """Switching a new file to WAL can report 'locked' while another process does the same; retry briefly."""
    for attempt in range(attempts):
        try:
            cursor.execute(statement)
            return
        except sqlite3.OperationalError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.05)


@contextmanager
def write_transaction(engine: Engine) -> Iterator[Connection]:
    """A connection inside BEGIN IMMEDIATE; commits on success, rolls back on error."""
    with engine.connect().execution_options(**{IMMEDIATE_OPTION: True}) as conn:
        with conn.begin():
            yield conn


@contextmanager
def read_connection(engine: Engine) -> Iterator[Connection]:
    with engine.connect() as conn:
        with conn.begin():
            yield conn
