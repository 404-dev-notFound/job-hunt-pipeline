import re
import sqlite3

import pytest
from sqlalchemy.exc import DatabaseError

from contracts.tables import SCHEMA_SQL_PATH, TABLE_OWNERS
from jhp.db import migrate
from jhp.db.engine import create_db_engine


def _schema_of(connection):
    """Structural fingerprint: normalised CREATE text, columns, foreign keys and indexes per table."""
    result = {}
    names = [r[0] for r in connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name != 'alembic_version'")]
    for name in sorted(names):
        sql = connection.execute("SELECT sql FROM sqlite_master WHERE name=?", (name,)).fetchone()[0]
        sql = re.sub(r"--[^\n]*", "", sql)
        result[name] = (
            re.sub(r"\s+", "", sql),
            connection.execute(f"PRAGMA table_xinfo({name})").fetchall(),
            connection.execute(f"PRAGMA foreign_key_list({name})").fetchall(),
            sorted(connection.execute(f"PRAGMA index_list({name})").fetchall()),
        )
    return result


def test_head_equals_schema_sql(engine, tmp_path):
    reference = sqlite3.connect(tmp_path / "reference.sqlite")
    reference.executescript(SCHEMA_SQL_PATH.read_text(encoding="utf-8"))
    with engine.connect() as conn:
        migrated = _schema_of(conn.connection.driver_connection)
    expected = _schema_of(reference)
    reference.close()
    assert set(migrated) == set(expected) == set(TABLE_OWNERS)
    for table in expected:
        assert migrated[table] == expected[table], table


def test_pragmas_applied_to_every_connection(engine):
    with engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        assert conn.exec_driver_sql("PRAGMA busy_timeout").scalar() == 5000


def test_upgrade_is_idempotent_and_reports_head(engine, tmp_path):
    assert migrate.current_revision(engine) == migrate.head_revision() == "0004"
    assert migrate.upgrade_database(engine, tmp_path / "backups") == "0004"


def test_fresh_database_gets_no_backup(tmp_path):
    eng = create_db_engine(tmp_path / "app.sqlite")
    migrate.upgrade_database(eng, tmp_path / "backups")
    assert not (tmp_path / "backups").exists()
    eng.dispose()


def test_backup_before_migrate(tmp_path, monkeypatch):
    eng = create_db_engine(tmp_path / "app.sqlite")
    migrate.upgrade_database(eng, tmp_path / "backups")
    with eng.begin() as conn:
        conn.exec_driver_sql("INSERT INTO settings(id) VALUES (1)")
        conn.exec_driver_sql("DELETE FROM alembic_version")  # pretend the database predates head
    monkeypatch.setattr(migrate.command, "upgrade", lambda cfg, rev: None)
    migrate.upgrade_database(eng, tmp_path / "backups")
    backups = list((tmp_path / "backups").glob("pre-migrate-*.sqlite"))
    assert len(backups) == 1
    copy = sqlite3.connect(backups[0])
    assert copy.execute("SELECT COUNT(*) FROM settings").fetchone()[0] == 1
    copy.close()
    eng.dispose()


def test_backups_are_pruned(tmp_path):
    eng = create_db_engine(tmp_path / "app.sqlite")
    migrate.upgrade_database(eng, tmp_path / "b")
    for index in range(8):
        migrate.backup_database(eng, tmp_path / "b", f"x{index}")
    assert len(list((tmp_path / "b").glob("pre-migrate-*.sqlite"))) == migrate.KEEP_BACKUPS
    eng.dispose()


def test_integrity_check_rejects_corruption(tmp_path):
    path = tmp_path / "app.sqlite"
    eng = create_db_engine(path)
    migrate.upgrade_database(eng, tmp_path / "backups")
    eng.dispose()
    data = bytearray(path.read_bytes())
    for offset in range(4096 + 100, min(len(data), 4096 * 3), 7):
        data[offset] ^= 0xFF
    path.write_bytes(bytes(data))
    for suffix in ("-wal", "-shm"):
        (tmp_path / f"app.sqlite{suffix}").unlink(missing_ok=True)
    broken = create_db_engine(path)
    with pytest.raises((migrate.MigrationError, DatabaseError)):
        migrate.integrity_check(broken)
    broken.dispose()


def test_two_processes_starting_together_both_end_at_head(tmp_path):
    import threading
    results, errors = [], []

    def start():
        eng = create_db_engine(tmp_path / "app.sqlite")
        try:
            results.append(migrate.upgrade_database(eng, tmp_path / "backups"))
        except Exception as exc:  # collected and asserted below
            errors.append(exc)
        finally:
            eng.dispose()

    threads = [threading.Thread(target=start) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and results == ["0004"] * 4
