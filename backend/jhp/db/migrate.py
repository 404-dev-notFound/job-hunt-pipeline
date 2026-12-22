"""Run Alembic migrations safely: integrity check, backup before any pending migration, check after.

A brand-new database is created without a backup (there is nothing to lose). An existing database
that is behind head is copied with SQLite's online backup API into JHP_DATA_DIR/backups first.
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, inspect, text

from jhp.db.engine import write_transaction

from alembic import command

MIGRATIONS_DIR = Path(__file__).with_name("migrations")
KEEP_BACKUPS = 5
BACKUP_PREFIX = "pre-migrate-"


class MigrationError(RuntimeError):
    """The database failed an integrity check or a migration."""


def _alembic_config(connection=None) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    if connection is not None:
        config.attributes["connection"] = connection
    return config


def head_revision() -> str:
    head = ScriptDirectory.from_config(_alembic_config()).get_current_head()
    if head is None:
        raise MigrationError("no migrations found")
    return head


def current_revision(engine: Engine) -> str | None:
    with engine.connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def integrity_check(engine: Engine) -> None:
    with engine.connect() as conn:
        rows = [row[0] for row in conn.exec_driver_sql("PRAGMA integrity_check")]
    if rows != ["ok"]:
        raise MigrationError("database integrity check failed")


def backup_database(engine: Engine, backups_dir: Path, label: str) -> Path:
    """Copy the live database with the SQLite backup API (consistent even in WAL mode)."""
    if backups_dir.is_symlink():
        raise MigrationError("backups directory is a symlink; refusing to write the backup there")
    backups_dir.mkdir(parents=True, exist_ok=True)
    target = backups_dir / f"{BACKUP_PREFIX}{label}-{time.strftime('%Y%m%dT%H%M%S', time.gmtime())}.sqlite"
    destination = sqlite3.connect(target)
    try:
        with engine.connect() as conn:
            conn.connection.driver_connection.backup(destination)
    finally:
        destination.close()
    target.chmod(0o600)
    _prune_backups(backups_dir)
    return target


def _prune_backups(backups_dir: Path) -> None:
    files = sorted(backups_dir.glob(f"{BACKUP_PREFIX}*.sqlite"), key=lambda p: p.stat().st_mtime)
    for old in files[:-KEEP_BACKUPS]:
        old.unlink()


def _has_user_tables(engine: Engine) -> bool:
    return bool(set(inspect(engine).get_table_names()) - {"alembic_version"})


def upgrade_database(engine: Engine, backups_dir: Path) -> str:
    """Bring the database to head. Returns the resulting revision."""
    existing = _has_user_tables(engine)
    if existing:
        integrity_check(engine)
    current, head = current_revision(engine), head_revision()
    if current == head:
        return head
    if existing:
        backup_database(engine, backups_dir, f"{current or 'none'}-to-{head}")
    try:
        # BEGIN IMMEDIATE serialises api and worker starting together: the loser waits, then sees head and does nothing.
        with write_transaction(engine) as conn:
            if MigrationContext.configure(conn).get_current_revision() != head:
                command.upgrade(_alembic_config(conn), "head")
    except Exception as exc:
        raise MigrationError(f"migration failed: {type(exc).__name__}") from exc
    integrity_check(engine)
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return head
