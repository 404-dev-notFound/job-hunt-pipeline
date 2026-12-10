"""SQLAlchemy Core tables for the shared schema (contract A2).

The tables are reflected from contracts/schema.sql applied to a private
in-memory SQLite database, so this module can never drift from the DDL.
Each package reads and writes only the tables it owns (TABLE_OWNERS), plus the
narrow inserts listed in SHARED_WRITERS.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from sqlalchemy import Engine, MetaData, Table, create_engine, event

SCHEMA_SQL_PATH = Path(__file__).with_name("schema.sql")

# Table -> the only package that writes it (matches the `-- owner WPn` comments in schema.sql).
TABLE_OWNERS: dict[str, str] = {
    "settings": "WP8",
    "profile": "WP8",
    "integrations": "WP8",
    "secrets": "WP1",
    "jobs": "WP1",
    "job_url_keys": "WP1",
    "job_sources": "WP1",
    "status_events": "WP1",
    "contacts": "WP1",
    "network_log": "WP1",
    "event_log": "WP1",
    "tasks": "WP6",
    "sources": "WP2",
    "scan_cycles": "WP2",
    "inbox": "WP3",
    "postings": "WP3",
    "posting_sightings": "WP2",
    "job_scores": "WP3",
    "ai_usage": "WP4",
    "llm_cache": "WP4",
    "fact_base": "WP5",
    "documents": "WP5",
    "schedule": "WP6",
    "runs": "WP6",
    "run_steps": "WP6",
    "ingest_tokens": "WP9",
    "source_events": "WP9",
}

# Exceptions to single ownership, all INSERT-only: sources land rows in `inbox`
# (WP3 consumes and marks them processed); any API router may queue a `tasks`
# row (WP6 runs it); every outbound component appends to `network_log`.
SHARED_WRITERS: dict[str, frozenset[str]] = {
    "inbox": frozenset({"WP2", "WP9"}),
    "tasks": frozenset({"WP1", "WP2", "WP4", "WP5", "WP8", "WP9"}),
    "network_log": frozenset({"WP2", "WP4", "WP9"}),
    "event_log": frozenset({"WP2", "WP3", "WP4", "WP5", "WP6", "WP8", "WP9"}),
}

# Value of run_steps.job_id for steps that belong to the whole run, not to one job.
RUN_LEVEL_JOB_ID = ""

SQLITE_PRAGMAS = ("PRAGMA journal_mode=WAL", "PRAGMA foreign_keys=ON", "PRAGMA busy_timeout=5000")


def _reflect() -> MetaData:
    ddl = SCHEMA_SQL_PATH.read_text(encoding="utf-8")
    engine = create_engine("sqlite://", creator=lambda: _connect_with_ddl(ddl))
    reflected = MetaData()
    reflected.reflect(bind=engine)
    engine.dispose()
    ordered = MetaData()
    for name in TABLE_OWNERS:
        reflected.tables[name].to_metadata(ordered)
    return ordered


def _connect_with_ddl(ddl: str) -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.executescript(ddl)
    return connection


def create_test_engine(path: Path | str) -> Engine:
    """An engine on a fresh SQLite file with schema.sql applied and the A2 pragmas on every connection.

    For tests and fakes only; production engines are built by WP1 (`jhp.db`), which owns migrations.
    """
    engine = create_engine(f"sqlite:///{Path(path).as_posix()}")

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        for pragma in SQLITE_PRAGMAS:
            cursor.execute(pragma)
        cursor.close()

    raw = engine.raw_connection()
    try:
        raw.driver_connection.executescript(SCHEMA_SQL_PATH.read_text(encoding="utf-8"))
    finally:
        raw.close()
    return engine


metadata: MetaData = _reflect()

settings: Table = metadata.tables["settings"]
profile: Table = metadata.tables["profile"]
integrations: Table = metadata.tables["integrations"]
secrets: Table = metadata.tables["secrets"]
jobs: Table = metadata.tables["jobs"]
job_url_keys: Table = metadata.tables["job_url_keys"]
job_sources: Table = metadata.tables["job_sources"]
status_events: Table = metadata.tables["status_events"]
contacts: Table = metadata.tables["contacts"]
network_log: Table = metadata.tables["network_log"]
event_log: Table = metadata.tables["event_log"]
tasks: Table = metadata.tables["tasks"]
sources: Table = metadata.tables["sources"]
scan_cycles: Table = metadata.tables["scan_cycles"]
inbox: Table = metadata.tables["inbox"]
postings: Table = metadata.tables["postings"]
posting_sightings: Table = metadata.tables["posting_sightings"]
job_scores: Table = metadata.tables["job_scores"]
ai_usage: Table = metadata.tables["ai_usage"]
llm_cache: Table = metadata.tables["llm_cache"]
fact_base: Table = metadata.tables["fact_base"]
documents: Table = metadata.tables["documents"]
schedule: Table = metadata.tables["schedule"]
runs: Table = metadata.tables["runs"]
run_steps: Table = metadata.tables["run_steps"]
ingest_tokens: Table = metadata.tables["ingest_tokens"]
source_events: Table = metadata.tables["source_events"]
