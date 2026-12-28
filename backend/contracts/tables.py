"""SQLAlchemy Core tables for the shared schema (contract A2).

The tables are reflected from contracts/schema.sql applied to a private
in-memory SQLite database, so this module can never drift from the DDL.
Each package reads and writes only the tables it owns (TABLE_OWNERS), plus the
narrow inserts listed in SHARED_WRITERS.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Engine, MetaData, Table, create_engine, event

SCHEMA_SQL_PATH = Path(__file__).with_name("schema.sql")

# Table -> the package that implements every write to it (matches the `-- owner WPn` comments in schema.sql).
# Other packages write only through the owner's repository port (REPO_PORTS) or a
# column-level INSERT listed in SHARED_WRITERS; WRITE_PATHS lists every known write.
TABLE_OWNERS: dict[str, str] = {
    "settings": "WP1",
    "profile": "WP8",
    "integrations": "WP9",
    "secrets": "WP1",
    "jobs": "WP1",
    "job_url_keys": "WP1",
    "job_sources": "WP1",
    "status_events": "WP1",
    "contacts": "WP1",
    "job_followups": "WP1",
    "network_log": "WP1",
    "event_log": "WP1",
    "tasks": "WP6",
    "sources": "WP2",
    "scan_cycles": "WP2",
    "scan_source_results": "WP2",
    "inbox": "WP3",
    "postings": "WP3",
    "posting_sightings": "WP2",
    "job_scores": "WP3",
    "ai_usage": "WP4",
    "llm_cache": "WP4",
    "fact_base": "WP5",
    "documents": "WP5",
    "cv_decisions": "WP5",
    "schedule": "WP6",
    "runs": "WP6",
    "run_steps": "WP6",
    "ingest_tokens": "WP9",
    "source_events": "WP9",
}

# Exceptions to single ownership, all INSERT-only and column-level (table -> package -> columns it
# may set): sources land rows in `inbox` (WP3 consumes and marks them processed); API routers queue
# `tasks` rows (WP6 runs them); outbound components append to `network_log`; everyone appends to
# `event_log`. Never UPDATE or DELETE through these.
_INBOX_INSERT = frozenset({"client_id", "origin", "source_id", "payload", "received_at"})
_TASK_INSERT = frozenset({"kind", "payload", "created_at"})
_NETWORK_LOG_INSERT = frozenset({"ts", "component", "host", "purpose", "status", "bytes"})
_EVENT_LOG_INSERT = frozenset({"ts", "action", "object_type", "object_id", "meta"})
SHARED_WRITERS: dict[str, dict[str, frozenset[str]]] = {
    "inbox": {"WP2": _INBOX_INSERT, "WP9": _INBOX_INSERT},
    "tasks": {wp: _TASK_INSERT for wp in ("WP1", "WP2", "WP4", "WP5", "WP8", "WP9")},
    "network_log": {wp: _NETWORK_LOG_INSERT for wp in ("WP2", "WP4", "WP9")},
    "event_log": {wp: _EVENT_LOG_INSERT for wp in ("WP2", "WP3", "WP4", "WP5", "WP6", "WP8", "WP9")},
}

# Repository Protocols in contracts/ports.py -> (implementing package, tables they write).
# The implementer must be the owner of every table listed.
REPO_PORTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "JobsRepo": ("WP1", ("jobs", "job_url_keys", "job_sources", "status_events")),
    "ContactsRepo": ("WP1", ("contacts",)),
    "SettingsRepo": ("WP1", ("settings",)),
    "SecretStore": ("WP1", ("secrets",)),
    "ProfileRepo": ("WP8", ("profile",)),
    "DocumentsRepo": ("WP5", ("documents",)),
}


@dataclass(frozen=True)
class WritePath:
    """One known write: `via` is "owner" (direct), "port:<Protocol>.<method>" or "insert" (SHARED_WRITERS)."""

    writer: str
    table: str
    via: str
    what: str


WRITE_PATHS: tuple[WritePath, ...] = (
    # jobs and their side tables (WP1 owner: PATCH /api/jobs/{id}, import_tracker, contacts router)
    WritePath("WP1", "jobs", "owner", "PATCH /api/jobs/{id}, scripts/import_tracker.py"),
    WritePath("WP1", "contacts", "owner", "POST /api/jobs/{id}/contacts, DELETE /api/contacts/{id}"),
    WritePath("WP3", "jobs", "port:JobsRepo.create_or_merge", "ingest: new job or merge"),
    WritePath("WP3", "job_url_keys", "port:JobsRepo.create_or_merge", "ingest: url keys"),
    WritePath("WP3", "job_sources", "port:JobsRepo.create_or_merge", "ingest: sighting per source"),
    WritePath("WP3", "jobs", "port:JobsRepo.set_score", "score_5, fit_summary, gaps"),
    WritePath("WP3", "jobs", "port:JobsRepo.set_status", "Queued / Below threshold after scoring"),
    WritePath("WP3", "status_events", "port:JobsRepo.set_status", "status history"),
    WritePath("WP5", "jobs", "port:JobsRepo.mark_prepared", "cv_flag, prepared_at, folder"),
    WritePath("WP5", "jobs", "port:JobsRepo.mark_reviewed", "POST /api/jobs/{id}/reviewed"),
    WritePath("WP6", "jobs", "port:JobsRepo.set_status", "Ready to review after finalize_job"),
    WritePath("WP6", "status_events", "port:JobsRepo.set_status", "status history"),
    WritePath("WP9", "contacts", "port:ContactsRepo.add", "Apollo contacts"),
    WritePath("WP5", "contacts", "port:ContactsRepo.set_draft", "outreach email_subject/email_body"),
    # settings, secrets, profile, integrations, documents
    WritePath("WP1", "settings", "owner", "PUT /api/settings"),
    WritePath("WP8", "settings", "port:SettingsRepo.update_section", "wizard state, privacy ack"),
    WritePath("WP4", "settings", "port:SettingsRepo.update_section", "circuit breaker: settings.ai.status"),
    WritePath("WP9", "settings", "port:SettingsRepo.update_section", "PUT /api/integrations/{apollo|tiers}"),
    WritePath("WP1", "secrets", "owner", "PUT/DELETE /api/secrets/{name}"),
    WritePath("WP4", "secrets", "port:SecretStore.set_status", "AI key test result"),
    WritePath("WP9", "secrets", "port:SecretStore.set_status", "Apollo/Gmail key test result"),
    WritePath("WP9", "secrets", "port:SecretStore.put", "gmail:refresh_token after the OAuth exchange"),
    WritePath("WP8", "profile", "owner", "PUT /api/profile"),
    WritePath("WP5", "profile", "port:ProfileRepo.set_base_cv_document", "POST /api/cv/upload"),
    WritePath("WP9", "integrations", "owner", "PUT /api/integrations/{name}, OAuth callback"),
    WritePath("WP5", "documents", "owner", "CV, tailored tex/pdf, drafts"),
    WritePath("WP5", "cv_decisions", "owner", "PUT /api/cv/decisions"),
    WritePath("WP6", "documents", "port:DocumentsRepo.add", "launch_html"),
    WritePath("WP1", "documents", "port:DocumentsRepo.add", "export_zip"),
    # shared INSERT-only tables
    WritePath("WP2", "inbox", "insert", "scan_step: one row per scanner job line"),
    WritePath("WP9", "inbox", "insert", "alerts, Gmail, eml/csv, paste, ingest API"),
    WritePath("WP3", "inbox", "owner", "process_inbox marks processed_at/result"),
    WritePath("WP2", "network_log", "insert", "scanner egress relayed from net lines"),
    WritePath("WP4", "network_log", "insert", "AI provider calls"),
    WritePath("WP9", "network_log", "insert", "Apollo, Gmail, RSS"),
    WritePath("WP1", "tasks", "insert", "export, delete-everything"),
    WritePath("WP2", "tasks", "insert", "add-url source detection"),
    WritePath("WP5", "tasks", "insert", "parse_cv after upload"),
    WritePath("WP8", "tasks", "insert", "test-ai, test-apollo, propose_template, dry run"),
    WritePath("WP9", "tasks", "insert", "fetch_url, gmail_exchange, gmail_revoke"),
    WritePath("WP6", "tasks", "owner", "task runner sets status/result"),
    WritePath("WP2", "scan_source_results", "owner", "scan_step: one row per source and scan, newest 50 scans kept"),
)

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
job_followups: Table = metadata.tables["job_followups"]
network_log: Table = metadata.tables["network_log"]
event_log: Table = metadata.tables["event_log"]
tasks: Table = metadata.tables["tasks"]
sources: Table = metadata.tables["sources"]
scan_cycles: Table = metadata.tables["scan_cycles"]
scan_source_results: Table = metadata.tables["scan_source_results"]
inbox: Table = metadata.tables["inbox"]
postings: Table = metadata.tables["postings"]
posting_sightings: Table = metadata.tables["posting_sightings"]
job_scores: Table = metadata.tables["job_scores"]
ai_usage: Table = metadata.tables["ai_usage"]
llm_cache: Table = metadata.tables["llm_cache"]
fact_base: Table = metadata.tables["fact_base"]
documents: Table = metadata.tables["documents"]
cv_decisions: Table = metadata.tables["cv_decisions"]
schedule: Table = metadata.tables["schedule"]
runs: Table = metadata.tables["runs"]
run_steps: Table = metadata.tables["run_steps"]
ingest_tokens: Table = metadata.tables["ingest_tokens"]
source_events: Table = metadata.tables["source_events"]
