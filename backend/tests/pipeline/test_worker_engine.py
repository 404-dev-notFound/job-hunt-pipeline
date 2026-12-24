"""Review blocker: the worker runs on WP1's engine, and its maintenance (nightly backup, pruning) works on that engine."""
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import insert, select

from contracts import tables
from jhp.db.engine import create_db_engine
from jhp.db.migrate import upgrade_database
from jhp.pipeline.clock import to_iso
from jhp.worker import main as worker_main
from jhp.worker.maintenance import BACKUPS_KEPT, Maintenance
from jhp.worker.service import WorkerService

NOW = datetime(2026, 12, 24, 6, 0, tzinfo=UTC)


@pytest.fixture
def wp1_engine(tmp_path):
    engine = create_db_engine(tmp_path / "app.sqlite")
    upgrade_database(engine, tmp_path / "migration-backups")
    yield engine
    engine.dispose()


def old(days):
    return to_iso(NOW - timedelta(days=days))


def test_the_worker_process_uses_wp1s_engine(tmp_path, monkeypatch):
    """Pins which engine main() opens: a revert to the pipeline's bare engine fails here."""
    for name, value in (("JHP_DATA_DIR", str(tmp_path / "data")), ("JHP_ENV", "test")):
        monkeypatch.setenv(name, value)
    (tmp_path / "data").mkdir()
    seen = {}

    def spy(engine):
        seen["engine"] = engine
        return None, None

    async def stop(*_args, **_kwargs):
        return 0

    monkeypatch.setattr(worker_main, "load_runtime", spy)
    monkeypatch.setattr(worker_main, "serve", stop)
    assert worker_main.main([]) == 0
    engine = seen["engine"]
    assert engine.hide_parameters is True  # create_db_engine: bound values never reach exception text
    with engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
    assert type(engine.dialect).__name__ == "SQLiteDialect_pysqlite" and engine.url.database.endswith("app.sqlite")
    engine.dispose()


def test_the_backup_is_written_and_restorable_on_the_wp1_engine(wp1_engine, tmp_path):
    with wp1_engine.begin() as conn:
        conn.execute(insert(tables.jobs).values(job_id="J-0001", status="Queued", created_at=old(1), company="Acme", role="ML"))
    made = Maintenance(wp1_engine, lambda: NOW, tmp_path).backup()
    assert made == tmp_path / "backups" / "app-20261224.sqlite" and made.is_file()
    assert not list((tmp_path / "backups").glob("*.partial"))
    copy = sqlite3.connect(made)
    try:
        assert copy.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert copy.execute("SELECT job_id, company FROM jobs").fetchall() == [("J-0001", "Acme")]
    finally:
        copy.close()
    restored = tmp_path / "restored"
    restored.mkdir()
    (restored / "app.sqlite").write_bytes(made.read_bytes())
    engine = create_db_engine(restored / "app.sqlite")  # a user restoring the file opens it with the product's own engine
    try:
        with engine.connect() as conn:
            assert conn.execute(select(tables.jobs.c.job_id)).scalar() == "J-0001"
    finally:
        engine.dispose()
    assert Maintenance(wp1_engine, lambda: NOW, tmp_path).backup() is None  # one per UTC day


def test_backups_are_rotated_to_the_newest_week(wp1_engine, tmp_path):
    folder = tmp_path / "backups"
    folder.mkdir()
    for day in range(1, 10):
        (folder / f"app-202612{day:02d}.sqlite").write_bytes(b"x")
    Maintenance(wp1_engine, lambda: NOW, tmp_path).backup()
    names = sorted(p.name for p in folder.glob("app-*.sqlite"))
    assert len(names) == BACKUPS_KEPT and names[-1] == "app-20261224.sqlite" and "app-20261201.sqlite" not in names


def test_pruning_works_on_the_wp1_engine(wp1_engine, tmp_path):
    with wp1_engine.begin() as conn:
        conn.execute(insert(tables.postings), [{"id": 1, "url_key": "a", "last_seen_at": old(100), "description_text": "old"},
                                               {"id": 2, "url_key": "b", "last_seen_at": old(1), "description_text": "new"}])
        conn.execute(insert(tables.llm_cache), [{"cache_key": "gone", "response": "{}", "expires_at": old(2)}])
    assert Maintenance(wp1_engine, lambda: NOW, tmp_path).prune() == {"postings": 1, "llm_cache": 1, "events": 0}


class Idle:
    def active_run(self):
        return None


def test_a_failing_backup_never_stops_the_pruning():
    calls = []

    class Maint:
        def backup(self):
            calls.append("backup")
            raise sqlite3.OperationalError("cannot VACUUM from within a transaction")

        def prune(self):
            calls.append("prune")
            return {}

    service = WorkerService.__new__(WorkerService)
    service._current, service.store, service.maintenance = None, Idle(), Maint()
    service._housekeeping()
    assert calls == ["backup", "prune"]


def test_a_failing_prune_does_not_hide_the_backup():
    calls = []

    class Maint:
        def backup(self):
            calls.append("backup")

        def prune(self):
            calls.append("prune")
            raise RuntimeError("busy")

    service = WorkerService.__new__(WorkerService)
    service._current, service.store, service.maintenance = None, Idle(), Maint()
    service._housekeeping()
    assert calls == ["backup", "prune"]
