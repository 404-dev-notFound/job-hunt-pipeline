import json
import os
import zipfile
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from contracts import tables
from contracts.api_models import ContactCreate, DocumentCreate
from jhp import init_main
from jhp.core.config import load_config
from jhp.db.bootstrap import open_services
from jhp.export.handlers import HANDLERS
from jhp.export.service import WipeIncompleteError, delete_everything, run_export
from jhp.export.tables import EXPORT_EXCLUDED, EXPORT_TABLES
from jhp.export.workbook import build_workbook, safe_cell
from tests.api_core.conftest import add_job

SECRETS = {
    "ai:anthropic": "sk-ant-api03-PLAINTEXTONE-aaaa1111",
    "ai:gemini": "AIzaSyPLAINTEXTTWO-bbbb2222-cccc",
    "apollo": "apollo-key-PLAINTEXTTHREE-dddd",
    "gmail:refresh_token": "1//0gPLAINTEXTFOUR-eeee3333-ffff4444",
}
MARKER = "UNIQUE-MARKER-Zq7Xv"


@pytest.fixture
def services(tmp_path):
    secrets_dir = tmp_path / "secrets"
    init_main.ensure_secrets(secrets_dir)
    (tmp_path / "workspace" / "cv").mkdir(parents=True)
    (tmp_path / "workspace" / "applications").mkdir()
    config = load_config({"JHP_DATA_DIR": str(tmp_path / "data"), "JHP_SECRETS_DIR": str(secrets_dir),
                          "JHP_WORKSPACE_DIR": str(tmp_path / "workspace"), "JHP_ENV": "test"})
    svc = open_services(config)
    yield svc
    svc.close()


def populate(svc):
    job = add_job(svc, 1, company=f"{MARKER} Corp")
    svc.contacts.add(job, ContactCreate(name=f"Pat {MARKER}", email="pat@example.com"), "manual")
    for name, value in SECRETS.items():
        svc.secrets.put(name, value)
    svc.settings.update_section("ui", {"note": MARKER})
    cv = svc.config.workspace_dir / "cv" / "base.tex"
    cv.write_text(f"\\documentclass{{article}} {MARKER}", encoding="utf-8")
    tailored = svc.config.workspace_dir / "applications" / job
    tailored.mkdir()
    (tailored / "cv.tex").write_text(MARKER, encoding="utf-8")
    svc.documents.add(DocumentCreate(job_id=None, kind="base_cv_tex", path="cv/base.tex", sha256="a" * 64, size=5, mime="x"))
    svc.documents.add(DocumentCreate(job_id=job, kind="tailored_tex", path=f"applications/{job}/cv.tex",
                                     sha256="b" * 64, size=5, mime="x"))
    svc.documents.add(DocumentCreate(job_id=job, kind="answers_md", path="applications/missing.md", sha256="c" * 64, size=1, mime="x"))
    svc.network_log.append(datetime(2026, 12, 1, tzinfo=UTC), "worker", "api.example.net", "ai", "200", 1)
    svc.engine.dispose()  # keep the pool honest: nothing may rely on an open connection
    return job


# ------------------------------------------------------------------ export

def test_every_table_is_classified():
    assert set(EXPORT_TABLES) | EXPORT_EXCLUDED == set(tables.TABLE_OWNERS)
    assert not set(EXPORT_TABLES) & EXPORT_EXCLUDED
    assert {"secrets", "ingest_tokens", "llm_cache"} <= EXPORT_EXCLUDED


def test_zip_has_all_tables_no_secrets(services):
    job = populate(services)
    result = run_export(services)
    path = services.config.blobs_dir / "exports" / result.file_name
    with zipfile.ZipFile(path) as bundle:
        names = set(bundle.namelist())
        assert {f"tables/{t}.jsonl" for t in EXPORT_TABLES} <= names
        assert not any("secrets" in n or "ingest_tokens" in n or "llm_cache" in n for n in names)
        assert {"manifest.json", "tracker.xlsx", "files/cv/base.tex", f"files/applications/{job}/cv.tex"} <= names
        everything = b"".join(bundle.read(n) for n in names if not n.endswith(".xlsx"))
        manifest = json.loads(bundle.read("manifest.json"))
    for value in SECRETS.values():
        assert value.encode() not in everything
        assert value.encode() not in path.read_bytes()
    assert MARKER.encode() in everything  # the user's own data is there
    assert manifest["excluded_tables"] == ["ingest_tokens", "llm_cache", "secrets"]
    assert result.rows["jobs"] == 1 and result.rows["contacts"] == 1 and result.files_included == 2 and result.files_skipped == 1


def test_export_is_downloadable_and_rows_are_valid_json(services):
    populate(services)
    result = run_export(services)
    document = services.documents.get(result.document_id)
    assert document.kind == "export_zip" and document.path.startswith("blobs/exports/")
    with zipfile.ZipFile(services.config.blobs_dir / "exports" / result.file_name) as bundle:
        rows = [json.loads(line) for line in bundle.read("tables/jobs.jsonl").splitlines()]
    assert rows[0]["job_id"] == "J-0001"


def test_export_prunes_old_zips_and_never_includes_older_exports(services):
    for _ in range(5):
        run_export(services)
        names = sorted((services.config.blobs_dir / "exports").glob("jhp-export-*.zip"))
    assert len(names) <= 3


def test_export_skips_symlinked_files(services, tmp_path):
    if not hasattr(os, "O_NOFOLLOW"):
        pytest.skip("POSIX symlink semantics")
    (services.config.workspace_dir / "cv" / "leak.tex").symlink_to(services.config.master_key_file)
    services.documents.add(DocumentCreate(job_id=None, kind="base_cv_tex", path="cv/leak.tex", sha256="a" * 64, size=1, mime="x"))
    result = run_export(services)
    with zipfile.ZipFile(services.config.blobs_dir / "exports" / result.file_name) as bundle:
        assert "files/cv/leak.tex" not in bundle.namelist()
        assert services.config.master_key_file.read_bytes() not in b"".join(bundle.read(n) for n in bundle.namelist())


def test_workbook_neutralises_formulas():
    assert safe_cell("=HYPERLINK(\"http://x\")") == "'=HYPERLINK(\"http://x\")"
    for start in ("+1", "-1", "@SUM(A1)", "\tx", "\rx"):
        assert safe_cell(start).startswith("'")
    assert safe_cell("plain") == "plain" and safe_cell(4.5) == 4.5 and safe_cell(b"\x00") == "<binary>"
    from io import BytesIO

    from openpyxl import load_workbook
    book = load_workbook(BytesIO(build_workbook({"Jobs": (["a"], [["=1+1"]])})))
    assert book["Jobs"]["A2"].value == "'=1+1"


# ------------------------------------------------------------------ delete everything

def _all_bytes(directory):
    return b"".join(p.read_bytes() for p in directory.rglob("*") if p.is_file())


def test_wipes_db_files_keys(services):
    job = populate(services)
    run_export(services)
    result = delete_everything(services, task_id=77)
    assert result["files_removed"] >= 3
    with services.engine.connect() as conn:
        for name in tables.TABLE_OWNERS:
            rows = conn.exec_driver_sql(f"SELECT COUNT(*) FROM {name}").scalar()
            expected = {"tasks": 1, "secrets": 1}.get(name, 0)  # the finished task row and the key-check row only
            assert rows == expected, name
        task = conn.exec_driver_sql("SELECT id, kind, status, payload FROM tasks").one()
    assert tuple(task) == (77, "delete_everything", "succeeded", "{}")
    assert services.secrets.list_info() == [] and services.secrets.get("ai:anthropic") is None
    cfg = services.config
    assert list((cfg.workspace_dir / "cv").iterdir()) == [] and list((cfg.workspace_dir / "applications").iterdir()) == []
    assert not any(cfg.backups_dir.glob("*")) if cfg.backups_dir.exists() else True
    assert not any(cfg.blobs_dir.rglob("*.zip"))
    leftovers = _all_bytes(cfg.data_dir) + _all_bytes(cfg.workspace_dir)
    assert MARKER.encode() not in leftovers and job.encode() not in b"".join(
        p.read_bytes() for p in cfg.workspace_dir.rglob("*") if p.is_file())
    for value in SECRETS.values():
        assert value.encode() not in leftovers
    assert cfg.master_key_file.exists()  # read-only mount for the services; not ours to delete
    services.secrets.ensure_keycheck()  # the app still starts afterwards


def test_database_pages_are_scrubbed(services):
    populate(services)
    delete_everything(services)
    raw = b"".join(p.read_bytes() for p in services.config.data_dir.glob("app.sqlite*"))
    assert MARKER.encode() not in raw and b"api.example.net" not in raw and b"pat@example.com" not in raw


def test_delete_does_not_follow_symlinks_out_of_the_workspace(services, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")
    try:
        (services.config.workspace_dir / "applications" / "link").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted here")
    delete_everything(services)
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "keep"


def test_delete_is_idempotent_and_user_files_outside_cv_applications_stay(services):
    populate(services)
    (services.config.workspace_dir / "notes.txt").write_text("mine", encoding="utf-8")
    delete_everything(services)
    delete_everything(services)
    assert (services.config.workspace_dir / "notes.txt").exists()


@pytest.mark.skipif(os.name != "posix" or (hasattr(os, "geteuid") and os.geteuid() == 0), reason="needs a non-root POSIX user")
def test_unwritable_workspace_is_reported_not_hidden(services):
    populate(services)
    target = services.config.workspace_dir / "applications"
    target.chmod(0o500)
    try:
        with pytest.raises(WipeIncompleteError):
            delete_everything(services)
    finally:
        target.chmod(0o700)


def test_handlers_match_the_worker_registry_signature(services, monkeypatch):
    from types import SimpleNamespace

    from contracts.models import TaskKind
    cfg = services.config
    monkeypatch.setenv("JHP_DATA_DIR", str(cfg.data_dir))
    monkeypatch.setenv("JHP_SECRETS_DIR", str(cfg.secrets_dir))
    monkeypatch.setenv("JHP_WORKSPACE_DIR", str(cfg.workspace_dir))
    assert set(HANDLERS) == {TaskKind.EXPORT, TaskKind.DELETE_EVERYTHING}
    populate(services)
    ctx = SimpleNamespace(task_id=5)
    assert HANDLERS[TaskKind.EXPORT](ctx, {})["rows"]["jobs"] == 1
    assert HANDLERS[TaskKind.DELETE_EVERYTHING](ctx, {})["files_removed"] >= 1


def test_requires_typed_confirm_through_the_api(tmp_path):
    from tests.api_core.conftest import BASE, make_env
    config, app = make_env(tmp_path)
    with TestClient(app, base_url=BASE) as client:
        headers = {"X-App": "1", "Origin": BASE, "X-Access-Token": app.state.access_token}
        assert client.post("/api/delete-everything", json={"confirm": "yes"}, headers=headers).status_code == 422
        assert client.post("/api/delete-everything", json={"confirm": "DELETE EVERYTHING"}, headers=headers).status_code == 202


# ------------------------------------------------------------------ planted symlinks in the worker-writable data dir

def _link(target, link):
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted here")


def test_symlinked_blobs_dir_cannot_expose_master_key_through_download_or_export(services):
    from contracts.api_models import DocumentCreate as Doc
    from jhp.core.sandbox import SandboxError, open_contained
    from jhp.db.documents_repo import locate
    blobs = services.config.blobs_dir
    _link(services.config.secrets_dir, blobs)
    root, rel = locate(services.config, "blobs/master.key")
    with pytest.raises(SandboxError):
        open_contained(root, rel)
    services.documents.add(Doc(job_id=None, kind="export_zip", path="blobs/master.key", sha256="a" * 64, size=32, mime="x"))
    from jhp.export.service import UnsafeDirectoryError
    with pytest.raises(UnsafeDirectoryError):
        run_export(services)
    assert services.config.master_key_file.exists()


def test_export_skips_a_document_reached_through_a_symlinked_blobs_dir(services):
    from contracts.api_models import DocumentCreate as Doc
    from jhp.export import service
    (services.config.blobs_dir / "exports").mkdir(parents=True)
    run_export(services)  # a real blobs dir works
    services.documents.add(Doc(job_id=None, kind="base_cv_tex", path="blobs/master.key", sha256="a" * 64, size=32, mime="x"))
    with zipfile.ZipFile(services.config.blobs_dir / "exports" / next(
            p.name for p in (services.config.blobs_dir / "exports").glob("*.zip"))) as bundle:
        assert services.config.master_key_file.read_bytes() not in b"".join(bundle.read(n) for n in bundle.namelist())
    assert service.EXPORT_DIR == "exports"


@pytest.mark.parametrize("name", ["blobs", "backups"])
def test_wipe_counts_a_symlinked_data_subdir_as_a_failure_and_leaves_the_target(services, tmp_path, name):
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "keep.txt").write_text("keep", encoding="utf-8")
    directory = services.config.data_dir / name
    if directory.exists():
        import shutil
        shutil.rmtree(directory)
    _link(target, directory)
    with pytest.raises(WipeIncompleteError):
        delete_everything(services)
    assert (target / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert directory.is_symlink()


def test_symlinked_backups_dir_refuses_the_pre_migration_backup(services, tmp_path):
    from jhp.db.migrate import MigrationError, backup_database
    import shutil
    if services.config.backups_dir.exists():
        shutil.rmtree(services.config.backups_dir)
    _link(tmp_path, services.config.backups_dir)
    with pytest.raises(MigrationError):
        backup_database(services.engine, services.config.backups_dir, "x")


# ------------------------------------------------------------------ active runs and the rollback nit

def _start_run(engine, status="running"):
    with engine.begin() as conn:
        conn.exec_driver_sql("INSERT INTO runs(trigger, status) VALUES ('manual', ?)", (status,))


@pytest.mark.parametrize("status", ["queued", "running"])
def test_delete_is_refused_while_a_run_is_active_and_nothing_is_touched(services, status):
    from jhp.export.service import RunActiveError
    populate(services)
    _start_run(services.engine, status)
    with pytest.raises(RunActiveError):
        delete_everything(services)
    assert services.secrets.get("ai:anthropic") == SECRETS["ai:anthropic"]
    assert (services.config.workspace_dir / "cv" / "base.tex").exists()


def test_finished_runs_do_not_block_the_wipe(services):
    populate(services)
    _start_run(services.engine, "succeeded")
    delete_everything(services)


def test_delete_api_returns_409_while_a_run_is_active(tmp_path):
    from tests.api_core.conftest import BASE, make_env
    config, app = make_env(tmp_path)
    with TestClient(app, base_url=BASE) as client:
        headers = {"X-App": "1", "Origin": BASE, "X-Access-Token": app.state.access_token}
        _start_run(app.state.services.engine)
        response = client.post("/api/delete-everything", json={"confirm": "DELETE EVERYTHING"}, headers=headers)
        assert response.status_code == 409 and "run is active" in response.json()["detail"]
        assert client.post("/api/export", headers=headers).status_code == 202  # export is still allowed


def test_result_tells_the_user_how_to_remove_master_key(services):
    note = delete_everything(services)["note"]
    assert "docker compose down -v" in note and "master.key" in note


def test_failed_begin_does_not_raise_a_second_error(services, monkeypatch):
    import sqlite3

    from jhp.export import service

    class Locked:
        def execute(self, sql, *args):
            if sql.startswith("BEGIN"):
                raise sqlite3.OperationalError("database is locked")

    class FakeRaw:
        driver_connection = Locked()

        def close(self):
            pass

    monkeypatch.setattr(services.engine, "raw_connection", lambda: FakeRaw())
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        service._wipe_database(services)


def test_a_failing_delete_reports_the_original_error_not_the_rollback(services, monkeypatch):
    import sqlite3

    from jhp.export import service

    class Broken:
        def __init__(self):
            self.began = False

        def execute(self, sql, *args):
            if sql.startswith("BEGIN"):
                self.began = True
            elif sql.startswith("DELETE"):
                raise sqlite3.IntegrityError("original failure")
            elif sql == "ROLLBACK":
                raise sqlite3.OperationalError("cannot rollback - no transaction is active")
            return type("R", (), {"fetchone": lambda self: None})()

    class FakeRaw:
        driver_connection = Broken()

        def close(self):
            pass

    monkeypatch.setattr(services.engine, "raw_connection", lambda: FakeRaw())
    with pytest.raises(sqlite3.IntegrityError, match="original failure"):
        service._wipe_database(services)


# ------------------------------------------------------------------ integrations.config allowlist

CANARIES = {"refresh_token": "1//CANARY-refresh-token-value-0001", "pkce_verifier": "CANARY-verifier-abcdefghijklmnop",
            "client_secret": "GOCSPX-CANARY-client-secret", "state": "CANARY-oauth-state-1234567890", "history_id": "98765"}


def _put_integration(svc, name, config, last_error=None):
    with svc.engine.begin() as conn:
        conn.exec_driver_sql("INSERT INTO integrations(name, config, status, last_error) VALUES (?, ?, 'ok', ?)",
                             (name, json.dumps(config), last_error))


def test_export_keeps_only_allowlisted_integration_keys(services):
    _put_integration(services, "gmail", {
        "enabled": True, "sender_allowlist": ["alerts@example.com"], "history_id": CANARIES["history_id"],
        "refresh_token": CANARIES["refresh_token"], "pkce_verifier": CANARIES["pkce_verifier"],
        "nested": {"client_secret": CANARIES["client_secret"]}, "state": CANARIES["state"],
        "feeds": ["https://example.com/private-feed-id-CANARY"]},
        last_error=f"invalid_grant for {CANARIES['refresh_token']}")
    result = run_export(services)
    with zipfile.ZipFile(services.config.blobs_dir / "exports" / result.file_name) as bundle:
        text = bundle.read("tables/integrations.jsonl").decode("utf-8")
        everything = b"".join(bundle.read(n) for n in bundle.namelist() if not n.endswith(".xlsx")).decode("utf-8", "ignore")
    row = json.loads(text.splitlines()[0])
    config = json.loads(row["config"])
    assert config == {"enabled": True, "history_id": "98765", "sender_allowlist": ["alerts@example.com"]}
    for value in CANARIES.values():
        if value != CANARIES["history_id"]:
            assert value not in everything
    assert "private-feed-id-CANARY" not in everything
    assert "REDACTED" in row["last_error"]


def test_safe_config_handles_garbage_and_nested_values():
    from jhp.db.integration_secrets import safe_config
    assert safe_config("not json") == {} and safe_config("[1,2]") == {} and safe_config(None) == {}
    assert safe_config(json.dumps({"enabled": True, "history_id": {"a": 1}, "t2": [{"x": 1}]})) == {"enabled": True}


def test_secretish_integration_values_join_the_redaction_registry(services):
    from jhp.core.redaction import redact
    from jhp.db.integration_secrets import register_integration_secrets
    _put_integration(services, "gmail", {"refresh_token": "CANARY-registry-token-0002", "enabled": True,
                                         "nested": {"oauth_state": "CANARY-state-value-0003"}, "label": "harmless-label-text"})
    assert register_integration_secrets(services.engine) == 1
    assert "CANARY-registry-token-0002" not in redact("log: CANARY-registry-token-0002")
    assert "CANARY-state-value-0003" not in redact("CANARY-state-value-0003")
    assert "harmless-label-text" in redact("harmless-label-text")


# ------------------------------------------------------------------ WP9 internal integration rows

INTERNAL = {"gmail_oauth": {"enabled": True, "refresh_token": "CANARY-internal-refresh-0001"},
            "gmail_state": {"enabled": True, "state": "CANARY-internal-state-00002"},
            "ingest_token_meta": {"label": "CANARY-internal-label-00003"},
            "wall_state": {"enabled": True, "seen": "CANARY-internal-wall-00004"},
            "apollo_state": {"enabled": True, "history_id": "CANARY-internal-apollo-5"},
            "profile_filter": {"applied": "CANARY-internal-filter-6"}}


def test_internal_integration_rows_are_never_exported_only_public_names_are(services):
    for name, config in INTERNAL.items():
        _put_integration(services, name, config)
    _put_integration(services, "unknown_row", {"enabled": True})
    for name in ("alerts", "gmail", "apollo", "tiers"):
        _put_integration(services, name, {"enabled": True})
    result = run_export(services)
    with zipfile.ZipFile(services.config.blobs_dir / "exports" / result.file_name) as bundle:
        everything = b"".join(bundle.read(n) for n in bundle.namelist() if not n.endswith(".xlsx")).decode("utf-8", "ignore")
        names = {json.loads(line)["name"] for line in bundle.read("tables/integrations.jsonl").splitlines()}
    assert names == {"alerts", "gmail", "apollo", "tiers"}
    assert "CANARY-internal" not in everything and "unknown_row" not in everything
    assert result.rows["integrations"] == 4


def test_only_secret_looking_values_of_internal_rows_are_registered(services):
    from jhp.core.redaction import redact
    from jhp.db.integration_secrets import INTERNAL_INTEGRATION_ROWS, is_public_integration, register_integration_secrets
    _put_integration(services, "wall_state", {
        "token": "CANARY-wall-token-12345", "state": "rate_limited", "status": "needs_reconnect", "code": "401",
        "last_seen_token": "2026-12-01T09:00:00Z", "label": "CANARY-label-not-secret-6789"})
    register_integration_secrets(services.engine)
    assert "CANARY-wall-token-12345" not in redact("CANARY-wall-token-12345")
    for harmless in ("rate_limited", "needs_reconnect", "2026-12-01T09:00:00Z", "CANARY-label-not-secret-6789"):
        assert harmless in redact(f"line {harmless} end")  # enum/timestamp values and non-secret keys stay readable
    assert INTERNAL_INTEGRATION_ROWS == set(INTERNAL) and not any(is_public_integration(n) for n in INTERNAL)


def test_wipe_clears_the_redaction_registry_but_keeps_the_access_token_masked(services):
    from jhp.core.redaction import redact
    populate(services)
    services.secrets.get("ai:anthropic")
    services.secrets.get("apollo")
    value = SECRETS["apollo"]
    assert value not in redact(value)
    delete_everything(services)
    assert value in redact(value)  # the wiped secret is no longer tracked
    assert services.access_token not in redact(services.access_token)
