"""Tests for the WP0 seam stubs: api app + router discovery, init secrets, worker loop, db pragmas, render watcher."""
import importlib.util
import os
import time
from pathlib import Path

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

from jhp import __version__
from jhp import init_main
from jhp.api import app as app_module
from jhp.db import engine
from jhp.worker import main as worker_main

REPO = Path(__file__).resolve().parents[3]


def _load_render_watcher():
    spec = importlib.util.spec_from_file_location("render_watcher", REPO / "render" / "watcher.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_healthz():
    client = TestClient(app_module.create_app())
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


def test_openapi_and_docs_are_not_served():
    client = TestClient(app_module.create_app())
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_discover_routers_includes_modules_exposing_router(tmp_path, monkeypatch):
    package_dir = tmp_path / "fake_routers"
    package_dir.mkdir()
    (package_dir / "__init__.py").write_text("", encoding="utf-8")
    (package_dir / "b_mod.py").write_text(
        "from fastapi import APIRouter\nrouter = APIRouter()\n@router.get('/api/b')\ndef b():\n    return {'b': 1}\n",
        encoding="utf-8",
    )
    (package_dir / "a_helpers.py").write_text("VALUE = 1\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    package = importlib.import_module("fake_routers")
    found = app_module.discover_routers(package)
    assert len(found) == 1 and isinstance(found[0], APIRouter)
    monkeypatch.setattr(app_module, "routers_package", package)
    monkeypatch.setattr(app_module, "discover_routers", lambda pkg=package: found)
    assert TestClient(app_module.create_app()).get("/api/b").json() == {"b": 1}


def test_shipped_routers_package_is_empty_so_far():
    assert app_module.discover_routers() == []


def test_init_creates_secrets_once(tmp_path):
    secrets_dir = tmp_path / "secrets"
    assert init_main.ensure_secrets(secrets_dir) == ["master.key", "scanner.token"]
    key = (secrets_dir / "master.key").read_bytes()
    token = (secrets_dir / "scanner.token").read_text(encoding="ascii")
    assert len(key) == 32
    assert len(token) == 64 and int(token, 16) >= 0
    assert init_main.ensure_secrets(secrets_dir) == []
    assert (secrets_dir / "master.key").read_bytes() == key


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_init_files_are_owner_read_only(tmp_path):
    init_main.ensure_secrets(tmp_path)
    for name in ("master.key", "scanner.token"):
        assert (tmp_path / name).stat().st_mode & 0o777 == 0o400


def test_init_refuses_wrong_size_key(tmp_path):
    (tmp_path / "master.key").write_bytes(b"short")
    with pytest.raises(init_main.InitError, match="unexpected size"):
        init_main.ensure_secrets(tmp_path)


def test_init_refuses_non_regular_file(tmp_path):
    (tmp_path / "master.key").mkdir()
    with pytest.raises(init_main.InitError, match="not a regular file"):
        init_main.ensure_secrets(tmp_path)


def test_init_main_reports_without_printing_secrets(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("JHP_SECRETS_DIR", str(tmp_path))
    assert init_main.main() == 0
    out = capsys.readouterr().out
    assert "created master.key, scanner.token" in out
    assert (tmp_path / "scanner.token").read_text(encoding="ascii") not in out
    assert init_main.main() == 0
    assert "already present" in capsys.readouterr().out


def test_init_main_fails_closed(tmp_path, monkeypatch, capsys):
    (tmp_path / "master.key").write_bytes(b"x")
    monkeypatch.setenv("JHP_SECRETS_DIR", str(tmp_path))
    assert init_main.main() == 1
    assert "refusing" in capsys.readouterr().err


def test_worker_beats_and_stops(tmp_path):
    heartbeat = tmp_path / "hb"
    worker = worker_main.Worker(heartbeat=heartbeat, tick=0.01)
    assert worker.run(max_ticks=2) == 2
    assert worker_main.heartbeat_is_fresh(heartbeat)
    worker.stop()
    assert worker.run() == 0


def test_worker_heartbeat_staleness(tmp_path):
    heartbeat = tmp_path / "hb"
    assert not worker_main.heartbeat_is_fresh(heartbeat)
    heartbeat.write_text(str(int(time.time()) - 1000), encoding="ascii")
    assert not worker_main.heartbeat_is_fresh(heartbeat)
    heartbeat.write_text("garbage", encoding="ascii")
    assert not worker_main.heartbeat_is_fresh(heartbeat)


def test_worker_healthcheck_flag(tmp_path, monkeypatch):
    heartbeat = tmp_path / "hb"
    monkeypatch.setattr(worker_main, "HEARTBEAT", heartbeat)
    assert worker_main.main(["--healthcheck"]) == 1
    heartbeat.write_text(str(int(time.time())), encoding="ascii")
    assert worker_main.main(["--healthcheck"]) == 0


def test_db_connect_applies_contract_pragmas(tmp_path):
    path = engine.database_path(tmp_path)
    assert path == tmp_path / "app.sqlite"
    connection = engine.connect(path)
    try:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    finally:
        connection.close()


def test_db_path_defaults_to_env(monkeypatch, tmp_path):
    monkeypatch.setenv("JHP_DATA_DIR", str(tmp_path))
    assert engine.database_path() == tmp_path / "app.sqlite"


def test_render_watcher_prepares_spool_and_beats(tmp_path):
    watcher = _load_render_watcher()
    heartbeat = tmp_path / "hb"
    runner = watcher.Watcher(spool=tmp_path / "spool", heartbeat=heartbeat)
    assert runner.run(max_polls=1) == 1
    assert sorted(p.name for p in (tmp_path / "spool").iterdir()) == ["in", "out", "work"]
    assert watcher.heartbeat_is_fresh(heartbeat)
    runner.stop()
    assert runner.run() == 0
    watcher.HEARTBEAT = heartbeat
    assert watcher.main(["--healthcheck"]) == 0

