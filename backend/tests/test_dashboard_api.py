import os
import time
from urllib.parse import urlsplit

import openpyxl
import pytest

from dashboard.workbook_api import (EditError, WorkbookLocked, find_workbook, load_data, save_edit,
                                    to_local_link)
from excel_io import export_workbook, read_user_edits
from store import Store


@pytest.fixture()
def root(tmp_path):
    apps = tmp_path / "applications" / "JOB-0001_acme_ai-engineer"
    apps.mkdir(parents=True)
    (apps / "cv.pdf").write_bytes(b"%PDF-1.4")
    store = Store(str(tmp_path / "t.db"))
    store.ingest([
        {"source": "career-ops", "company": "Acme AI", "role": "AI Engineer", "location": "Dubai",
         "url": "https://linkedin.com/jobs/view/1", "score_career_ops": 4.5, "fit_summary": "LLM match"},
        {"source": "ai-job-search", "company": "Beta", "role": "Data Analyst", "location": "Dubai",
         "url": "https://x.com/2", "score_career_ops": 2.0},
    ])
    store.save_prep({"job_id": "JOB-0001", "folder": str(apps), "cv_path": str(apps / "cv.pdf"),
                     "cv_flag": "tailored", "linkedin_name": "Jane", "linkedin_url": "https://linkedin.com/in/jane",
                     "linkedin_note": "Hi Jane",
                     "contacts": [{"name": "Bo", "title": "CTO", "email": "bo@acme.ai",
                                   "email_subject": "Hi", "email_body": "Body"}]})
    store.log_run({"found": 2, "new": 2})
    export_workbook(store, str(tmp_path / "Job_Applications_Tracker.xlsx"))
    return tmp_path


def test_find_workbook_prefers_newest_copy(root):
    main = root / "Job_Applications_Tracker.xlsx"
    assert find_workbook(root) == main
    copy = root / "Job_Applications_Tracker (updated 10-00-00).xlsx"
    copy.write_bytes(main.read_bytes())
    os.utime(copy, (time.time() + 60, time.time() + 60))
    assert find_workbook(root) == copy


def test_find_workbook_missing(tmp_path):
    assert find_workbook(tmp_path) is None


def test_load_data_shapes(root):
    data = load_data(root)
    job = data["jobs"][0]
    assert job["job_id"] == "JOB-0001" and job["status"] == "Ready to review"
    assert job["score"] == 4.5 and job["fit_summary"] == "LLM match"
    assert job["links"]["apply"] == "https://linkedin.com/jobs/view/1"
    assert job["links"]["cv"] == "/files/JOB-0001_acme_ai-engineer/cv.pdf"
    assert job["links"]["prep"] == "/files/JOB-0001_acme_ai-engineer/launch.html"
    assert job["links"]["linkedin"] == "https://linkedin.com/in/jane"
    email = urlsplit(job["emails"][0]["url"])
    assert job["emails"][0]["label"].endswith("Bo")
    assert (email.scheme, email.hostname, email.path) == ("https", "mail.google.com", "/mail/")
    assert [j["job_id"] for j in data["below"]] == ["JOB-0002"]
    assert data["contacts"][0]["email"] == "bo@acme.ai"
    assert data["runs"][0]["found"] == 2
    assert data["meta"]["workbook"].endswith("Job_Applications_Tracker.xlsx")
    assert data["meta"]["statuses"][0] == "Queued"


def test_load_data_without_workbook(tmp_path):
    data = load_data(tmp_path)
    assert data["jobs"] == [] and data["meta"]["workbook"] is None


def test_to_local_link_only_inside_applications(root):
    inside = (root / "applications" / "JOB-0001_acme_ai-engineer" / "cv.pdf").resolve().as_uri()
    assert to_local_link(inside, root) == "/files/JOB-0001_acme_ai-engineer/cv.pdf"
    outside = (root / "t.db").resolve().as_uri()
    assert to_local_link(outside, root) == ""
    assert to_local_link("javascript:alert(1)", root) == ""
    assert to_local_link("https://ok.com/a", root) == "https://ok.com/a"


def test_save_edit_is_seen_by_pipeline_sync(root):
    path = save_edit(root, "JOB-0001", {"status": "Applied", "applied_date": "2026-11-18", "notes": "via portal"})
    edits = read_user_edits(str(path))
    assert {"job_id": "JOB-0001", "status": "Applied", "applied_date": "2026-11-18", "notes": "via portal"} in edits
    assert load_data(root)["jobs"][0]["status"] == "Applied"


def test_save_edit_on_below_threshold_row(root):
    save_edit(root, "JOB-0002", {"status": "Queued"})
    assert {"job_id": "JOB-0002", "status": "Queued"} in read_user_edits(str(root / "Job_Applications_Tracker.xlsx"))


def test_save_edit_keeps_hyperlinks_and_hidden_sheet(root):
    path = save_edit(root, "JOB-0001", {"notes": "x"})
    wb = openpyxl.load_workbook(path)
    assert wb["_exported"].sheet_state == "hidden"
    assert load_data(root)["jobs"][0]["links"]["cv"].startswith("/files/")


@pytest.mark.parametrize("fields,message", [
    ({"status": "Hired!!"}, "status"),
    ({"status": "Needs scoring"}, "status"),
    ({"applied_date": "18/11/2026"}, "date"),
    ({"notes": "x" * 2001}, "notes"),
    ({"score": 5}, "field"),
    ({}, "nothing"),
])
def test_save_edit_validates(root, fields, message):
    with pytest.raises(EditError, match=message):
        save_edit(root, "JOB-0001", fields)


def test_save_edit_unknown_job(root):
    with pytest.raises(EditError, match="not found"):
        save_edit(root, "JOB-9999", {"notes": "x"})


def test_blank_date_clears_cell(root):
    save_edit(root, "JOB-0001", {"applied_date": "2026-11-18"})
    save_edit(root, "JOB-0001", {"applied_date": ""})
    assert load_data(root)["jobs"][0]["applied_date"] == ""


def test_locked_workbook_raises(root, monkeypatch):
    def boom(self, filename):
        raise PermissionError("locked by Excel")
    monkeypatch.setattr(openpyxl.Workbook, "save", boom)
    with pytest.raises(WorkbookLocked):
        save_edit(root, "JOB-0001", {"notes": "x"})


def test_follow_up_due_is_computed(root):
    save_edit(root, "JOB-0001", {"status": "Applied", "applied_date": "2026-11-10"})
    assert load_data(root)["jobs"][0]["follow_up_due"] == "2026-11-17"
