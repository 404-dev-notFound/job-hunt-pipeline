import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import openpyxl
import pytest

import excel_io
from excel_io import JOB_COLUMNS, export_workbook, read_user_edits
from store import Store


@pytest.fixture()
def store(tmp_path):
    s = Store(str(tmp_path / "t.db"))
    s.ingest([
        {"source": "career-ops", "company": "Acme AI", "role": "AI Engineer", "location": "Dubai",
         "url": "https://linkedin.com/jobs/view/1", "score_career_ops": 4.5},
        {"source": "ai-job-search", "company": "Beta", "role": "Data Analyst", "location": "Dubai",
         "url": "https://x.com/2", "score_ai_job_search": 50},
    ])
    folder = tmp_path / "applications" / "JOB-0001_acme-ai_ai-engineer"
    s.save_prep({"job_id": "JOB-0001", "folder": str(folder), "cv_path": str(folder / "cv.pdf"),
                 "cv_flag": "tailored", "linkedin_url": "https://linkedin.com/in/jane", "linkedin_note": "Hi",
                 "contacts": [{"name": "Bo", "title": "CTO", "email": "bo@acme.ai",
                               "email_subject": "Hi", "email_body": "Body"}]})
    return s


def headers(ws):
    return [c.value for c in ws[1]]


def test_export_writes_all_sheets_and_rows(store, tmp_path):
    out = export_workbook(store, str(tmp_path / "T.xlsx"))
    wb = openpyxl.load_workbook(out)
    assert [n for n in wb.sheetnames if wb[n].sheet_state == "visible"] == ["Jobs", "Contacts", "Below threshold", "Run log", "How to use"]
    assert headers(wb["Jobs"]) == JOB_COLUMNS
    assert wb["Jobs"].max_row == 2
    assert wb["Below threshold"].max_row == 2
    assert wb["Contacts"].max_row == 2


def test_review_and_go_links_to_launch_page(store, tmp_path):
    wb = openpyxl.load_workbook(export_workbook(store, str(tmp_path / "T.xlsx")))
    ws = wb["Jobs"]
    col = JOB_COLUMNS.index("▶ Review & Go") + 1
    target = ws.cell(row=2, column=col).hyperlink.target
    assert target.startswith("file:///") and target.endswith("launch.html")
    email_col = JOB_COLUMNS.index("Email 1") + 1
    email = urlsplit(ws.cell(row=2, column=email_col).hyperlink.target)
    assert (email.scheme, email.hostname, email.path) == ("https", "mail.google.com", "/mail/")


def test_status_column_has_dropdown(store, tmp_path):
    ws = openpyxl.load_workbook(export_workbook(store, str(tmp_path / "T.xlsx")))["Jobs"]
    validations = ws.data_validations.dataValidation
    assert any("Applied" in (dv.formula1 or "") for dv in validations)


def test_read_back_user_edits(store, tmp_path):
    path = export_workbook(store, str(tmp_path / "T.xlsx"))
    wb = openpyxl.load_workbook(path)
    ws = wb["Jobs"]
    ws.cell(row=2, column=JOB_COLUMNS.index("Status") + 1, value="Applied")
    ws.cell(row=2, column=JOB_COLUMNS.index("Applied date") + 1, value=datetime(2026, 11, 16))
    ws.cell(row=2, column=JOB_COLUMNS.index("Notes") + 1, value="sent via portal")
    wb.save(path)
    edits = read_user_edits(path)
    row = next(e for e in edits if e["job_id"] == "JOB-0001")
    assert row["status"] == "Applied"
    assert row["applied_date"] == "2026-11-16"
    assert row["notes"] == "sent via portal"
    assert store.apply_user_edits(edits) == 1


def test_read_user_edits_missing_file_returns_empty(tmp_path):
    assert read_user_edits(str(tmp_path / "nope.xlsx")) == []


def test_follow_up_due_is_seven_days_after_applied(store, tmp_path):
    store.apply_user_edits([{"job_id": "JOB-0001", "status": "Applied", "applied_date": "2026-11-16"}])
    ws = openpyxl.load_workbook(export_workbook(store, str(tmp_path / "T.xlsx")))["Jobs"]
    assert ws.cell(row=2, column=JOB_COLUMNS.index("Follow-up due") + 1).value == "2026-11-23"


def test_locked_workbook_falls_back_to_dated_copy(store, tmp_path, monkeypatch):
    main = tmp_path / "T.xlsx"
    real_save = openpyxl.Workbook.save

    def fake_save(self, filename):
        if Path(filename) == main:
            raise PermissionError("locked")
        return real_save(self, filename)

    monkeypatch.setattr(openpyxl.Workbook, "save", fake_save)
    out = export_workbook(store, str(main))
    assert re.search(r"T \(updated \d{2}-\d{2}-\d{2}\)\.xlsx$", out)
    assert Path(out).exists() and not main.exists()

    monkeypatch.setattr(openpyxl.Workbook, "save", real_save)
    out2 = export_workbook(store, str(main))
    assert out2 == str(main)
    assert not Path(out).exists(), "old fallback copies are cleaned once the main file is writable"


def test_read_user_edits_while_file_is_open(store, tmp_path):
    path = export_workbook(store, str(tmp_path / "T.xlsx"))
    _set(path, "JOB-0001", "Notes", "edited")
    with open(path, "rb"):
        assert any(e["job_id"] == "JOB-0001" for e in read_user_edits(path))


def test_none_values_render_blank(store, tmp_path):
    ws = openpyxl.load_workbook(export_workbook(store, str(tmp_path / "T.xlsx")))["Jobs"]
    col = JOB_COLUMNS.index("ai-job-search score") + 1
    assert ws.cell(row=2, column=col).value in (None, "")


def test_module_has_status_list():
    assert "Applied" in excel_io.DROPDOWN_STATUSES


# ---- review fixes ----
def _set(path, job_id, header, value):
    wb = openpyxl.load_workbook(path)
    ws = wb["Jobs"]
    hdr = [c.value for c in ws[1]]
    for row in ws.iter_rows(min_row=2):
        if row[0].value == job_id:
            row[hdr.index(header)].value = value
    wb.save(path)


def test_stale_workbook_does_not_revert_system_status(store, tmp_path):
    store.ingest([{"source": "x", "company": "Gamma", "role": "AI Engineer", "location": "Dubai",
                   "url": "https://g.com/1", "score_career_ops": 4.4}])
    path = export_workbook(store, str(tmp_path / "T.xlsx"))          # JOB-0003 exported as Queued
    store.save_prep({"job_id": "JOB-0003", "folder": str(tmp_path / "g")})  # now Ready to review
    assert store.apply_user_edits(read_user_edits(path)) == 0
    assert store.get("JOB-0003")["status"] == "Ready to review"


def test_only_real_user_changes_are_returned(store, tmp_path):
    path = export_workbook(store, str(tmp_path / "T.xlsx"))
    assert read_user_edits(path) == []
    _set(path, "JOB-0001", "Status", "Applied")
    assert read_user_edits(path) == [{"job_id": "JOB-0001", "status": "Applied"}]


def test_edits_in_dated_copy_are_synced(store, tmp_path, monkeypatch):
    main = tmp_path / "T.xlsx"
    export_workbook(store, str(main))
    real_save = openpyxl.Workbook.save
    monkeypatch.setattr(openpyxl.Workbook, "save",
                        lambda self, f: (_ for _ in ()).throw(PermissionError()) if Path(f) == main else real_save(self, f))
    copy = export_workbook(store, str(main))
    monkeypatch.setattr(openpyxl.Workbook, "save", real_save)
    _set(copy, "JOB-0001", "Status", "Applied")
    edits = excel_io.read_all_user_edits(str(main))
    assert {"job_id": "JOB-0001", "status": "Applied"} in edits


def test_second_lock_in_same_minute_gets_unique_name(store, tmp_path, monkeypatch):
    main = tmp_path / "T.xlsx"
    real_save = openpyxl.Workbook.save
    taken = []

    def fake(self, f):
        if Path(f) == main or Path(f) in taken[:1]:
            raise PermissionError()
        taken.append(Path(f))
        return real_save(self, f)

    monkeypatch.setattr(openpyxl.Workbook, "save", fake)
    first = export_workbook(store, str(main))
    taken.insert(0, Path(first))
    second = export_workbook(store, str(main))
    assert second != first and Path(second).exists()


def test_javascript_urls_are_not_linked(tmp_path):
    s = Store(str(tmp_path / "x.db"))
    s.ingest([{"source": "x", "company": "Evil", "role": "AI Engineer", "location": "Dubai",
               "url": "javascript:alert(1)"}])
    ws = openpyxl.load_workbook(export_workbook(s, str(tmp_path / "X.xlsx")))["Jobs"]
    col = JOB_COLUMNS.index("Apply link") + 1
    assert ws.cell(row=2, column=col).hyperlink is None
