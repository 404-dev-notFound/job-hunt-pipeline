"""Contract tests for contracts/schema.sql, contracts/tables.py and the generated JSON schemas (A2, A5-A7)."""
import json
import re
import sqlite3
from pathlib import Path

import pydantic
import pytest
from sqlalchemy import insert, select

from contracts import jsonschemas, models, ports, tables
from contracts.fixtures import load_fixture_json

CONTRACTS_DIR = Path(__file__).resolve().parents[2] / "contracts"
SCHEMA_SQL = CONTRACTS_DIR / "schema.sql"
OWNER_LINE = re.compile(r"^-- owner (WP\d+)", re.MULTILINE)
CREATE_TABLE = re.compile(r"CREATE TABLE (\w+)\(")
NOW = "2026-12-09T00:00:00Z"


def _table_names(connection):
    rows = connection.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
    return {r[0] for r in rows}


def test_schema_sql_applies(sqlite_db):
    assert _table_names(sqlite_db) == set(tables.TABLE_OWNERS)
    assert sqlite_db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert sqlite_db.execute("PRAGMA foreign_key_check").fetchall() == []
    assert sqlite_db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_schema_sql_is_idempotent_safe_to_reapply_on_empty_db():
    connection = sqlite3.connect(":memory:")
    connection.executescript(SCHEMA_SQL.read_text(encoding="utf-8"))
    assert _table_names(connection) == set(tables.TABLE_OWNERS)


def test_every_table_has_exactly_one_owner_comment_matching_tables_py():
    text = SCHEMA_SQL.read_text(encoding="utf-8")
    owner = None
    seen = {}
    for line in text.splitlines():
        match = OWNER_LINE.match(line)
        if match:
            owner = match.group(1)
        created = CREATE_TABLE.search(line)
        if created:
            assert owner, f"table {created.group(1)} has no owner comment above it"
            seen[created.group(1)] = owner
    assert seen == tables.TABLE_OWNERS


def test_tables_py_matches_schema_sql_columns(sqlite_db):
    for name, table in tables.metadata.tables.items():
        live = [row[1] for row in sqlite_db.execute(f"PRAGMA table_info({name})")]
        assert [c.name for c in table.columns] == live, name


def test_tables_py_exposes_every_table_as_attribute():
    for name in tables.TABLE_OWNERS:
        assert getattr(tables, name) is tables.metadata.tables[name]


def test_shared_writers_are_owned_tables():
    assert set(tables.SHARED_WRITERS) <= set(tables.TABLE_OWNERS)
    assert set(tables.SHARED_WRITERS["inbox"]) >= {"WP2", "WP9"}


def test_shared_writer_columns_exist_and_exclude_owner_columns():
    for name, writers in tables.SHARED_WRITERS.items():
        columns = {c.name for c in tables.metadata.tables[name].columns}
        for package, allowed in writers.items():
            assert allowed and allowed <= columns, (name, package, allowed - columns)
            assert package != tables.TABLE_OWNERS[name], f"{package} owns {name}; it needs no shared entry"
    assert "processed_at" not in tables.SHARED_WRITERS["inbox"]["WP2"]
    assert "status" not in tables.SHARED_WRITERS["tasks"]["WP1"]


def test_repo_ports_are_protocols_implemented_by_the_table_owner():
    for port_name, (implementer, written) in tables.REPO_PORTS.items():
        proto = getattr(ports, port_name)
        assert getattr(proto, "_is_protocol", False), port_name
        for table in written:
            assert tables.TABLE_OWNERS[table] == implementer, (port_name, table)


def _port_method(via):
    port_name, method = via.removeprefix("port:").split(".")
    return port_name, method


def test_every_known_write_path_is_owner_port_or_shared_insert():
    for path in tables.WRITE_PATHS:
        owner = tables.TABLE_OWNERS[path.table]
        if path.via == "owner":
            assert path.writer == owner, f"{path} claims ownership of a table owned by {owner}"
        elif path.via == "insert":
            assert path.writer in tables.SHARED_WRITERS.get(path.table, {}), f"{path} is not in SHARED_WRITERS"
        else:
            assert path.via.startswith("port:"), path
            port_name, method = _port_method(path.via)
            implementer, written = tables.REPO_PORTS[port_name]
            assert path.table in written and implementer == owner, path
            assert callable(getattr(getattr(ports, port_name), method, None)), f"{port_name}.{method} missing"


def test_every_non_owner_write_named_by_the_review_is_routed():
    routed = {(p.writer, p.table) for p in tables.WRITE_PATHS}
    for needed in (
        ("WP3", "jobs"), ("WP3", "job_url_keys"), ("WP3", "job_sources"), ("WP3", "status_events"),
        ("WP5", "jobs"), ("WP6", "jobs"), ("WP9", "contacts"), ("WP5", "contacts"), ("WP4", "settings"),
        ("WP8", "settings"), ("WP9", "settings"), ("WP9", "integrations"), ("WP4", "secrets"), ("WP9", "secrets"),
        ("WP5", "profile"), ("WP6", "documents"), ("WP1", "documents"),
    ):
        assert needed in routed, needed


def test_jobs_repo_exposes_the_writes_other_packages_need():
    for method in ("create_or_merge", "set_score", "set_status", "mark_prepared", "mark_reviewed"):
        assert callable(getattr(ports.JobsRepo, method))
    for method in ("find_by_url_keys", "jobs_for_company"):  # the read side WP3 needs for matching and cooldowns
        assert callable(getattr(ports.JobsRepo, method))
    assert "ONLY" in (ports.JobsRepo.create_or_merge.__doc__ or "") and "USER_OWNED" in ports.JobsRepo.create_or_merge.__doc__
    assert callable(ports.ContactsRepo.add) and callable(ports.SettingsRepo.update_section)
    assert callable(ports.SecretStore.set_status) and callable(ports.SecretStore.list_info)
    assert callable(ports.DocumentsRepo.add) and callable(ports.ProfileRepo.set_base_cv_document)


def test_job_upsert_requires_url_keys_and_https_url():
    raw = load_fixture_json("job_upsert.json")
    assert ports.JobUpsert.model_validate(raw).url_keys
    with pytest.raises(pydantic.ValidationError):
        ports.JobUpsert.model_validate({**raw, "url_keys": []})
    with pytest.raises(pydantic.ValidationError):
        ports.JobUpsert.model_validate({**raw, "url": "http://example.com/job"})


def test_core_tables_work_through_sqlalchemy(tmp_path):
    engine = tables.create_test_engine(tmp_path / "core.sqlite")
    with engine.begin() as conn:
        conn.execute(insert(tables.jobs).values(job_id="J-0001", status="Queued", created_at=NOW))
        conn.execute(insert(tables.status_events).values(job_id="J-0001", to_status="Queued", source="system", at=NOW))
        rows = conn.execute(select(tables.jobs.c.job_id, tables.jobs.c.status)).all()
    assert rows == [("J-0001", "Queued")]


def test_job_status_check_matches_contract(sqlite_db):
    for status in models.JOB_STATUSES:
        sqlite_db.execute("INSERT INTO jobs(job_id, status, created_at) VALUES (?, ?, ?)", (f"J-{status}", status, NOW))
    with pytest.raises(sqlite3.IntegrityError):
        sqlite_db.execute("INSERT INTO jobs(job_id, status, created_at) VALUES ('J-x', 'Submitted', ?)", (NOW,))


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO settings(id, wizard) VALUES (1, 'not json')",
        "INSERT INTO tasks(kind, payload, created_at) VALUES ('export', '{oops', '2026-12-09')",
        "INSERT INTO inbox(origin, payload, received_at) VALUES ('paste', '[1,', '2026-12-09')",
        "INSERT INTO fact_base(kind, data) VALUES ('skill', 'nope')",
    ],
)
def test_json_columns_reject_invalid_json(sqlite_db, sql):
    with pytest.raises(sqlite3.IntegrityError):
        sqlite_db.execute(sql)


def test_singleton_tables_refuse_second_row(sqlite_db):
    sqlite_db.execute("INSERT INTO settings(id) VALUES (1)")
    with pytest.raises(sqlite3.IntegrityError):
        sqlite_db.execute("INSERT INTO settings(id) VALUES (2)")


def test_foreign_keys_enforced(sqlite_db):
    with pytest.raises(sqlite3.IntegrityError):
        sqlite_db.execute("INSERT INTO job_url_keys(url_key, job_id) VALUES ('k', 'J-missing')")


def test_description_text_capped_at_12000(sqlite_db):
    with pytest.raises(sqlite3.IntegrityError):
        sqlite_db.execute("INSERT INTO postings(description_text) VALUES (?)", ("x" * 12001,))


def test_run_steps_unique_per_run_name_job(sqlite_db):
    sqlite_db.execute("INSERT INTO run_steps(run_id, name, job_id) VALUES (1, 'triage', 'J-0001')")
    with pytest.raises(sqlite3.IntegrityError):
        sqlite_db.execute("INSERT INTO run_steps(run_id, name, job_id) VALUES (1, 'triage', 'J-0001')")


@pytest.mark.parametrize("filename", sorted(jsonschemas.SCHEMA_FILES))
def test_json_schemas_match_models(filename):
    committed = json.loads((CONTRACTS_DIR / filename).read_text(encoding="utf-8"))
    assert committed == jsonschemas.build(filename), f"{filename} is stale: run python -m contracts.jsonschemas"


def test_json_schema_files_are_canonical_text():
    for filename in jsonschemas.SCHEMA_FILES:
        text = (CONTRACTS_DIR / filename).read_text(encoding="utf-8")
        assert text == jsonschemas.render(filename)


def _check_values(sqlite_db, table, column):
    sql = sqlite_db.execute("SELECT sql FROM sqlite_master WHERE name = ?", (table,)).fetchone()[0]
    match = re.search(rf"{column} TEXT[^,]*?CHECK\({column} IN \(([^)]*)\)\)", sql)
    assert match, f"{table}.{column} has no IN (...) CHECK"
    return {v.strip().strip("'") for v in match.group(1).split(",")}


def test_network_log_checks_match_the_contract_enums(sqlite_db):
    assert _check_values(sqlite_db, "network_log", "component") == set(models.NET_COMPONENTS)
    assert _check_values(sqlite_db, "network_log", "purpose") == set(models.NET_PURPOSES)
    with pytest.raises(sqlite3.IntegrityError):
        sqlite_db.execute("INSERT INTO network_log(ts, component, host, purpose) VALUES (?, 'api', 'x', 'ai')", (NOW,))
    with pytest.raises(sqlite3.IntegrityError):
        sqlite_db.execute("INSERT INTO network_log(ts, component, host, purpose) VALUES (?, 'worker', 'x', 'ads')", (NOW,))
    sqlite_db.execute("INSERT INTO network_log(ts, component, host, purpose, status, bytes) "
                      "VALUES (?, 'scanner', 'jobs.example.com', 'job_source', '200', 10)", (NOW,))


def test_postings_remote_scope_is_json(sqlite_db):
    sqlite_db.execute("INSERT INTO postings(url_key, remote_scope) VALUES ('k1', '[\"EMEA\"]')")
    with pytest.raises(sqlite3.IntegrityError):
        sqlite_db.execute("INSERT INTO postings(url_key, remote_scope) VALUES ('k2', 'EMEA')")
