import importlib.util
import sqlite3
from pathlib import Path

import pytest

from jhp.db.jobs_repo import SqlJobsRepo
from jhp.db.tracker_import import import_legacy_tracker

REPO = Path(__file__).resolve().parents[3]


LEGACY_SCHEMA = """
CREATE TABLE jobs (job_id TEXT PRIMARY KEY, first_seen TEXT, sources TEXT, company TEXT, company_key TEXT, domain TEXT,
  role TEXT, role_key TEXT, location TEXT, city_key TEXT, work_mode TEXT, url TEXT, apply_url TEXT, visa_note TEXT,
  score REAL, fit_summary TEXT, gaps TEXT, status TEXT, folder TEXT, cv_flag TEXT, prepared_date TEXT, applied_date TEXT,
  emailed_date TEXT, linkedin_date TEXT, notes TEXT);
CREATE TABLE job_urls (url_key TEXT PRIMARY KEY, job_id TEXT, seen_at TEXT);
CREATE TABLE contacts (id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT, company TEXT, name TEXT, title TEXT, email TEXT,
  linkedin_url TEXT, source TEXT, credit_used INTEGER, email_subject TEXT, email_body TEXT, contacted_date TEXT);
"""


def legacy_db(tmp_path):
    """A tracker.db in the legacy layout of backend/store.py, built here so the test survives its removal."""
    path = tmp_path / "tracker.db"
    db = sqlite3.connect(path)
    db.executescript(LEGACY_SCHEMA)
    db.execute("INSERT INTO jobs VALUES ('JOB-0001','2026-11-01T09:00','[\"Example board\"]','Example Corp','examplecorp','',"
               "'Data Engineer','data engineer','Dubai','dubai','','https://example.com/jobs/1','https://example.com/apply/1',"
               "'',4.4,'fits','','Queued','','','','','','','')")
    db.execute("INSERT INTO jobs VALUES ('JOB-0002','2026-11-02T09:00','[\"Other board\"]','Sample Ltd','sampleltd','',"
               "'ML Engineer','ml engineer','Abu Dhabi','abu dhabi','','http://example.org/jobs/2','',"
               "'',NULL,'','','Applied','','','','2026-11-03T10:00','','',\"=cmd|' /C calc'!A0\")")
    db.execute("INSERT INTO job_urls VALUES ('example.com/jobs/1','JOB-0001','2026-11-01T09:00')")
    db.execute("INSERT INTO job_urls VALUES ('example.org/jobs/2','JOB-0002','2026-11-02T09:00')")
    db.execute("INSERT INTO contacts (job_id, company, name, title, email, source, credit_used) VALUES "
               "('JOB-0001','Example Corp','Pat Example','Recruiter','pat@example.com','apollo',1)")
    db.commit()
    db.close()
    return path


def test_store_db_round_trip(engine, tmp_path):
    report = import_legacy_tracker(engine, legacy_db(tmp_path))
    assert (report.imported, report.skipped_existing, report.contacts) == (2, 0, 1)
    jobs = SqlJobsRepo(engine)
    first, second = jobs.get("J-0001"), jobs.get("J-0002")
    assert (first.company, first.status, first.score_5, first.origin) == ("Example Corp", "Queued", 4.4, "import")
    assert first.url == "https://example.com/jobs/1" and first.apply_url == "https://example.com/apply/1"
    assert second.status == "Applied" and second.url is None  # legacy http:// is hidden from the https-only API model
    assert second.notes.startswith("=cmd")  # kept verbatim; the export workbook neutralises it
    assert [(e.to_status, e.source) for e in jobs.events("J-0002")] == [("Applied", "import")]
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT COUNT(*) FROM job_url_keys").scalar() == 2
        assert conn.exec_driver_sql("SELECT label FROM job_sources WHERE job_id='J-0001'").scalar() == "Example board"
        assert tuple(conn.exec_driver_sql("SELECT source, credit_used FROM contacts").one()) == ("apollo", 1)


def test_second_run_is_idempotent(engine, tmp_path):
    path = legacy_db(tmp_path)
    import_legacy_tracker(engine, path)
    again = import_legacy_tracker(engine, path)
    assert (again.imported, again.skipped_existing) == (0, 2)


def test_ids_continue_after_existing_jobs(engine, tmp_path):
    from contracts.ports import JobSourceRef, JobUpsert
    SqlJobsRepo(engine).create_or_merge(JobUpsert(
        merge_into=None, posting_id=None, origin="url", company="Other", company_key="o", role="R", role_key="r",
        url="https://example.net/x", url_keys=["zz"], source=JobSourceRef(source_id=None, label="x", url="https://example.net/x")))
    import_legacy_tracker(engine, legacy_db(tmp_path))
    assert SqlJobsRepo(engine).get("J-0003").company == "Sample Ltd"


def test_legacy_file_is_not_modified(engine, tmp_path):
    path = legacy_db(tmp_path)
    before = path.read_bytes()
    import_legacy_tracker(engine, path)
    assert path.read_bytes() == before


def test_cli(tmp_path, capsys):
    spec = importlib.util.spec_from_file_location("import_tracker", REPO / "scripts" / "import_tracker.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.main([str(tmp_path / "missing.db"), "--data-dir", str(tmp_path / "d")]) == 1
    assert module.main([str(legacy_db(tmp_path)), "--data-dir", str(tmp_path / "d")]) == 0
    assert "imported 2" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        module.main([])
