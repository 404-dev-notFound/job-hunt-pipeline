import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import insert, select

from contracts import tables
from jhp.pipeline.clock import to_iso
from jhp.pipeline.events import DbEventSink
from jhp.worker.maintenance import BACKUPS_KEPT, Maintenance
from contracts.api_models import SseRunFinished

NOW = datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc)


def old(days):
    return to_iso(NOW - timedelta(days=days))


def seed(engine):
    with engine.begin() as conn:
        conn.execute(insert(tables.postings), [
            {"id": 1, "url_key": "a", "last_seen_at": old(100), "description_text": "old unreferenced"},
            {"id": 2, "url_key": "b", "last_seen_at": old(100), "description_text": "old but a job points at it"},
            {"id": 3, "url_key": "c", "last_seen_at": old(10), "description_text": "recent"},
        ])
        conn.execute(insert(tables.jobs).values(job_id="J-0001", status="Queued", created_at=old(100), posting_id=2,
                                                company="Acme", role="ML"))
        conn.execute(insert(tables.posting_sightings), [{"posting_id": 1, "scan_cycle_id": 1, "seen_at": old(100)},
                                                        {"posting_id": 2, "scan_cycle_id": 1, "seen_at": old(100)}])
        conn.execute(insert(tables.llm_cache), [
            {"cache_key": "expired", "response": "{}", "expires_at": old(31)},
            {"cache_key": "fresh", "response": "{}", "expires_at": to_iso(NOW + timedelta(days=5))}])


def test_prune_removes_only_unreferenced_old_postings_and_expired_cache(engine, tmp_path):
    seed(engine)
    result = Maintenance(engine, lambda: NOW, tmp_path).prune()
    assert result == {"postings": 1, "llm_cache": 1, "events": 0}
    with engine.connect() as conn:
        assert sorted(r.id for r in conn.execute(select(tables.postings.c.id))) == [2, 3]
        assert [r.cache_key for r in conn.execute(select(tables.llm_cache.c.cache_key))] == ["fresh"]
        assert [r.posting_id for r in conn.execute(select(tables.posting_sightings.c.posting_id))] == [2]


def test_jobs_text_never_pruned(engine, tmp_path):
    seed(engine)
    with engine.begin() as conn:
        conn.execute(tables.jobs.update().values(fit_summary="keep me", notes="my note", gaps="gap"))
    Maintenance(engine, lambda: NOW + timedelta(days=3650), tmp_path).prune()
    with engine.connect() as conn:
        row = conn.execute(select(tables.jobs)).one()
    assert (row.fit_summary, row.notes, row.gaps, row.company) == ("keep me", "my note", "gap", "Acme")


def test_prune_drops_old_sse_events_only(engine, tmp_path):
    sink = DbEventSink(engine, lambda: NOW - timedelta(days=30))
    sink.emit(SseRunFinished(type="run_finished", run_id=1, status="succeeded"))
    assert Maintenance(engine, lambda: NOW, tmp_path).prune()["events"] == 1


def test_backup_creates_a_consistent_copy_once_per_day(engine, tmp_path):
    seed(engine)
    m = Maintenance(engine, lambda: NOW, tmp_path)
    path = m.backup()
    assert path == tmp_path / "backups" / "app-20261209.sqlite" and path.is_file()
    assert m.backup() is None
    copy = sqlite3.connect(path)
    try:
        assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert copy.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1
    finally:
        copy.close()


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_a_backup_is_readable_by_its_owner_only_from_the_first_byte(engine, tmp_path, monkeypatch):
    seen = []
    replace = Path.replace
    monkeypatch.setattr(Path, "replace", lambda self, target: (seen.append(self.stat().st_mode & 0o777), replace(self, target))[1])
    old_umask = os.umask(0o022)
    try:
        made = Maintenance(engine, lambda: NOW, tmp_path).backup()
    finally:
        os.umask(old_umask)
    assert seen == [0o600] and made.stat().st_mode & 0o777 == 0o600


def test_backups_keep_only_the_newest_seven(engine, tmp_path):
    for day in range(1, 11):
        Maintenance(engine, lambda day=day: datetime(2026, 12, day, 6, 0, tzinfo=timezone.utc), tmp_path).backup()
    names = sorted(p.name for p in (tmp_path / "backups").iterdir())
    assert len(names) == BACKUPS_KEPT == 7 and names[0] == "app-20261204.sqlite" and names[-1] == "app-20261210.sqlite"


def test_unrelated_files_in_backups_are_left_alone(engine, tmp_path):
    (tmp_path / "backups").mkdir()
    (tmp_path / "backups" / "notes.txt").write_text("x", encoding="utf-8")
    for day in range(1, 10):
        Maintenance(engine, lambda day=day: datetime(2026, 12, day, 6, 0, tzinfo=timezone.utc), tmp_path).backup()
    assert (tmp_path / "backups" / "notes.txt").exists()
