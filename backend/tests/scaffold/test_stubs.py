"""Tests for the WP0 seam stubs: init secrets, worker loop, db pragmas, render watcher (stdlib only)."""
import importlib.util
import os
import time
from pathlib import Path

import pytest

from jhp import init_main
from jhp.db import engine
from jhp.worker import main as worker_main

REPO = Path(__file__).resolve().parents[3]


def _load_render_watcher():
    spec = importlib.util.spec_from_file_location("render_watcher", REPO / "render" / "watcher.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
@pytest.mark.parametrize("mode", [0o440, 0o404, 0o600 | 0o004])
def test_init_refuses_group_or_world_readable_key(tmp_path, mode):
    key = tmp_path / "master.key"
    key.write_bytes(b"k" * 32)
    key.chmod(mode)
    with pytest.raises(init_main.InitError, match="readable by group or others"):
        init_main.ensure_secrets(tmp_path)


def test_init_leaves_no_temporary_files(tmp_path):
    init_main.ensure_secrets(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["master.key", "scanner.token"]


def test_init_handles_short_writes(tmp_path, monkeypatch):
    real_write = os.write
    monkeypatch.setattr(init_main.os, "write", lambda fd, data: real_write(fd, bytes(data[:3])))
    init_main.ensure_secrets(tmp_path)
    assert len((tmp_path / "master.key").read_bytes()) == 32
    assert len((tmp_path / "scanner.token").read_bytes()) == 64


def test_init_never_clobbers_an_existing_name(tmp_path, monkeypatch):
    real_link = os.link

    def racing_link(src, dst):
        Path(dst).write_bytes(b"x" * 32)  # another writer wins the race
        return real_link(src, dst)

    monkeypatch.setattr(init_main.os, "link", racing_link)
    assert init_main._write_once(tmp_path / "master.key", b"y" * 32) is False
    assert (tmp_path / "master.key").read_bytes() == b"x" * 32
    assert sorted(p.name for p in tmp_path.iterdir()) == ["master.key"]


def test_init_write_failure_removes_the_temporary_file(tmp_path, monkeypatch):
    monkeypatch.setattr(init_main.os, "fsync", lambda fd: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        init_main._write_once(tmp_path / "master.key", b"z" * 32)
    assert list(tmp_path.iterdir()) == []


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
    assert out == init_main.CREATED_MESSAGE
    assert (tmp_path / "scanner.token").read_text(encoding="ascii") not in out
    assert init_main.main() == 0
    assert capsys.readouterr().out == init_main.PRESENT_MESSAGE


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

