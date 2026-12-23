"""Migrations after 0001 (contract follow-up): each one upgrades a database that already holds rows."""
import json

import pytest
from sqlalchemy.exc import IntegrityError

from jhp.db import migrate
from jhp.db.engine import create_db_engine, write_transaction


def _database_at(tmp_path, revision):
    eng = create_db_engine(tmp_path / "old.sqlite")
    with write_transaction(eng) as conn:
        migrate.command.upgrade(migrate._alembic_config(conn), revision)
    return eng


def _upgrade(eng, tmp_path):
    return migrate.upgrade_database(eng, tmp_path / "backups")


def test_ingest_tokens_migration_keeps_rows_and_backfills_from_the_stopgap_meta_row(tmp_path):
    eng = _database_at(tmp_path, "0001")
    meta = {"1": {"client": "extension", "expires_at": None}, "2": {"client": "contrib", "expires_at": "2027-01-01T00:00:00Z"}}
    with write_transaction(eng) as conn:
        conn.exec_driver_sql(
            "INSERT INTO ingest_tokens(id, token_sha256, label, scope, created_at, last_used_at) VALUES"
            " (1, 'a1', 'browser', 'ingest', '2026-12-01T00:00:00Z', '2026-12-02T00:00:00Z'),"
            " (2, 'b2', 'cli', NULL, '2026-12-01T00:00:00Z', NULL),"
            " (3, 'c3', 'orphan', 'ingest', '2026-12-01T00:00:00Z', NULL)")
        conn.exec_driver_sql("INSERT INTO integrations(name, config, status) VALUES ('ingest_token_meta', ?, 'internal')",
                             (json.dumps(meta),))
    assert _upgrade(eng, tmp_path) == migrate.head_revision()
    with eng.connect() as conn:
        rows = conn.exec_driver_sql(
            "SELECT id, token_sha256, label, scope, client, expires_at, last_used_at FROM ingest_tokens ORDER BY id").all()
    assert [tuple(r) for r in rows] == [
        (1, "a1", "browser", "ingest", "extension", None, "2026-12-02T00:00:00Z"),
        (2, "b2", "cli", "ingest", "contrib", "2027-01-01T00:00:00Z", None),
        (3, "c3", "orphan", "ingest", None, None, None),  # no metadata: stays NULL, which the gateway treats as unusable
    ]
    eng.dispose()


def test_ingest_tokens_migration_survives_a_malformed_meta_row(tmp_path):
    eng = _database_at(tmp_path, "0001")
    with write_transaction(eng) as conn:
        conn.exec_driver_sql("INSERT INTO ingest_tokens(token_sha256, label, created_at) VALUES ('x', 'l', 't')")
        conn.exec_driver_sql("INSERT INTO integrations(name, config) VALUES ('ingest_token_meta', '[1, 2]')")
    _upgrade(eng, tmp_path)
    with eng.connect() as conn:
        assert conn.exec_driver_sql("SELECT client, expires_at FROM ingest_tokens").one() == (None, None)
    eng.dispose()


def test_ingest_tokens_scope_and_client_are_checked(engine):
    def insert(**extra):
        columns = {"token_sha256": "h" + str(len(extra)) + str(sorted(extra.items())), "created_at": "2026-12-01T00:00:00Z", **extra}
        with write_transaction(engine) as conn:
            conn.exec_driver_sql(
                f"INSERT INTO ingest_tokens({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})", tuple(columns.values()))

    insert()  # a WP9 stopgap insert (no client, no expires_at, default scope) keeps working
    insert(client="extension", expires_at="2027-01-01T00:00:00Z")
    insert(client="contrib")
    for bad in ({"scope": "admin"}, {"scope": "read"}, {"client": "browser"}, {"client": ""}):
        with pytest.raises(IntegrityError):
            insert(**bad)
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT DISTINCT scope FROM ingest_tokens").all() == [("ingest",)]


def test_ingest_tokens_scope_cannot_be_null(engine):
    with pytest.raises(IntegrityError), write_transaction(engine) as conn:
        conn.exec_driver_sql("INSERT INTO ingest_tokens(token_sha256, scope, created_at) VALUES ('n', NULL, 't')")


def test_cv_decisions_migration_creates_the_table_on_an_existing_database(tmp_path):
    eng = _database_at(tmp_path, "0002")
    with write_transaction(eng) as conn:
        conn.exec_driver_sql("INSERT INTO jobs(job_id, status, created_at) VALUES ('J-0001', 'Queued', 't')")
    assert _upgrade(eng, tmp_path) == migrate.head_revision()
    with eng.connect() as conn:
        assert conn.exec_driver_sql("SELECT COUNT(*) FROM cv_decisions").scalar() == 0
        assert conn.exec_driver_sql("SELECT status FROM jobs").scalar() == "Queued"
    eng.dispose()


def _decide(engine, job_id="J-0001", slot_id="summary", decision="accepted"):
    with write_transaction(engine) as conn:
        conn.exec_driver_sql("INSERT OR IGNORE INTO jobs(job_id, status, created_at) VALUES ('J-0001', 'Queued', 't')")
        conn.exec_driver_sql(
            "INSERT INTO cv_decisions(job_id, slot_id, decision, decided_at) VALUES (?, ?, ?, 't')", (job_id, slot_id, decision))


def test_cv_decisions_one_row_per_job_and_slot_with_a_closed_decision_set(engine):
    _decide(engine)
    _decide(engine, slot_id="exp1.b2", decision="dismissed")
    for args in ({"decision": "maybe"}, {"slot_id": "summary"}, {"job_id": "J-9999", "slot_id": "x"}):  # bad value, duplicate, no job
        with pytest.raises(IntegrityError):
            _decide(engine, **args)
    with pytest.raises(IntegrityError), write_transaction(engine) as conn:
        conn.exec_driver_sql("INSERT INTO cv_decisions(job_id, slot_id, decision, decided_at) VALUES ('J-0001', NULL, 'accepted', 't')")


def test_cv_decisions_follow_their_job_when_it_is_removed(engine):
    _decide(engine)
    with write_transaction(engine) as conn:
        conn.exec_driver_sql("DELETE FROM jobs WHERE job_id='J-0001'")
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT COUNT(*) FROM cv_decisions").scalar() == 0
