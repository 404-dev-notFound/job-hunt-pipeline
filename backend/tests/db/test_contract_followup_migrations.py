"""Migrations after 0001 (contract follow-up): each one upgrades a database that already holds rows."""
import hashlib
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


def _old_token(conn, token_id, token, revoked_at=None, client=None, expires_at=None):
    conn.exec_driver_sql(
        "INSERT INTO ingest_tokens(id, token_sha256, label, created_at, revoked_at, client, expires_at) VALUES (?, ?, 'l', '2026-12-01T00:00:00Z', ?, ?, ?)",
        (token_id, hashlib.sha256(token.encode()).hexdigest(), revoked_at, client, expires_at))


def _put_meta(conn, text):
    conn.exec_driver_sql("INSERT INTO integrations(name, config, status) VALUES ('ingest_token_meta', ?, 'internal')", (text,))


def test_0005_moves_the_metadata_of_tokens_issued_after_0002_into_the_table_and_drops_the_row(tmp_path):
    """The code of revision 0004 still wrote `client` and `expires_at` only to the stopgap row."""
    from contracts import tables
    from jhp.integrations.tokens import IngestTokenStore

    names = ["jhp_it_" + letter * 43 for letter in "ABCDEFG"]
    eng = _database_at(tmp_path, "0004")
    with write_transaction(eng) as conn:
        for number, token in enumerate(names[:6], start=1):
            _old_token(conn, number, token, revoked_at="2026-12-02T00:00:00Z" if number == 4 else None)
        _old_token(conn, 7, names[6], client="contrib", expires_at="2099-01-01T00:00:00Z")  # filled by 0002 already
        _put_meta(conn, json.dumps({
            "1": {"client": "extension", "expires_at": None}, "2": {"client": "contrib", "expires_at": "2099-01-01T00:00:00Z"},
            "3": {"client": "contrib", "expires_at": "2020-01-01T00:00:00Z"}, "4": {"client": "extension", "expires_at": None},
            "5": {"client": "contrib", "expires_at": "whenever"}, "7": {"client": "extension", "expires_at": None}}))
        conn.exec_driver_sql("INSERT INTO integrations(name, config, status) VALUES ('wall_state', '{}', 'internal')")
    assert _upgrade(eng, tmp_path) == migrate.head_revision()
    with eng.connect() as conn:
        rows = conn.exec_driver_sql("SELECT id, client, expires_at FROM ingest_tokens ORDER BY id").all()
        left = conn.exec_driver_sql("SELECT name FROM integrations").all()
    assert [tuple(r) for r in rows] == [
        (1, "extension", None), (2, "contrib", "2099-01-01T00:00:00Z"), (3, "contrib", "2020-01-01T00:00:00Z"), (4, "extension", None),
        (5, None, None),  # unreadable expiry: unusable rather than valid forever
        (6, None, None), (7, "contrib", "2099-01-01T00:00:00Z")]
    assert left == [("wall_state",)]
    store = IngestTokenStore(eng)
    accepted = [store.authenticate(token) for token in names]
    assert [a.client if a else None for a in accepted] == ["extension", "contrib", None, None, None, None, "contrib"]
    assert tables.ingest_tokens.c.client is not None and list((tmp_path / "backups").iterdir()), "a backup was written first"
    eng.dispose()


@pytest.mark.parametrize("text", ["[1, 2]", "null", '{"1": "x"}', '{"1": {"client": "admin"}}'])
def test_0005_survives_a_malformed_meta_row_and_removes_it(tmp_path, text):
    eng = _database_at(tmp_path, "0004")
    with write_transaction(eng) as conn:
        _old_token(conn, 1, "x")
        _put_meta(conn, text)
    _upgrade(eng, tmp_path)
    with eng.connect() as conn:
        assert conn.exec_driver_sql("SELECT client, expires_at FROM ingest_tokens").one() == (None, None)
        assert conn.exec_driver_sql("SELECT COUNT(*) FROM integrations").scalar() == 0
    eng.dispose()


def test_0005_on_a_database_without_tokens_or_metadata_changes_nothing_and_can_be_undone(tmp_path):
    eng = _database_at(tmp_path, "0004")
    _upgrade(eng, tmp_path)
    with write_transaction(eng) as conn:
        migrate.command.downgrade(migrate._alembic_config(conn), "0004")
        assert conn.exec_driver_sql("SELECT COUNT(*) FROM integrations").scalar() == 0
    eng.dispose()


def test_0005_downgrade_gives_the_older_code_its_metadata_row_back(tmp_path):
    eng = _database_at(tmp_path, "0005")
    with write_transaction(eng) as conn:
        _old_token(conn, 1, "a", client="contrib", expires_at="2099-01-01T00:00:00Z")
        _old_token(conn, 2, "b")
        migrate.command.downgrade(migrate._alembic_config(conn), "0004")
        meta = conn.exec_driver_sql("SELECT config, status FROM integrations WHERE name='ingest_token_meta'").one()
    assert json.loads(meta[0]) == {"1": {"client": "contrib", "expires_at": "2099-01-01T00:00:00Z"}} and meta[1] == "internal"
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


def test_job_scores_evaluation_column_is_added_to_existing_rows_as_null(tmp_path):
    eng = _database_at(tmp_path, "0003")
    with write_transaction(eng) as conn:
        conn.exec_driver_sql(
            "INSERT INTO job_scores(job_id, scorer, fit_100, created_at) VALUES ('J-0001', 'evaluate', 80, 't')")
    assert _upgrade(eng, tmp_path) == migrate.head_revision()
    with eng.connect() as conn:
        assert conn.exec_driver_sql("SELECT fit_100, evaluation FROM job_scores").one() == (80, None)
    eng.dispose()


def test_job_scores_evaluation_holds_the_contract_evaluation_json_only_when_valid(engine):
    from contracts.fixtures import load_fixture
    from contracts.models import Evaluation

    stored = load_fixture("evaluation.json").model_dump_json()
    with write_transaction(engine) as conn:
        conn.exec_driver_sql(
            "INSERT INTO job_scores(job_id, scorer, evaluation, created_at) VALUES ('J-0001', 'evaluate', ?, 't')", (stored,))
    with engine.connect() as conn:
        raw = conn.exec_driver_sql("SELECT evaluation FROM job_scores").scalar()
    assert Evaluation.model_validate_json(raw) == load_fixture("evaluation.json")
    with pytest.raises(IntegrityError), write_transaction(engine) as conn:
        conn.exec_driver_sql("INSERT INTO job_scores(job_id, scorer, evaluation, created_at) VALUES ('J-0001', 'evaluate', '{not json', 't')")


def test_0006_adds_the_source_health_columns_keeps_the_rows_and_can_be_undone(tmp_path):
    eng = _database_at(tmp_path, "0005")
    with write_transaction(eng) as conn:
        conn.exec_driver_sql("INSERT INTO sources(id, scope, name, kind, enabled, fail_count) VALUES (56, 'seed', 'Acme', 'ats_api', 0, 5)")
    _upgrade(eng, tmp_path)
    with write_transaction(eng) as conn:
        assert conn.exec_driver_sql("SELECT enabled, fail_count, status_reason, next_retry_at FROM sources").one() == (0, 5, None, None)
        conn.exec_driver_sql("UPDATE sources SET status_reason='auto_disabled'")
        migrate.command.downgrade(migrate._alembic_config(conn), "0005")
        columns = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(sources)")}
        assert not columns & {"status_reason", "next_retry_at"}
        assert conn.exec_driver_sql("SELECT id, enabled, fail_count FROM sources").one() == (56, 0, 5)
    eng.dispose()
