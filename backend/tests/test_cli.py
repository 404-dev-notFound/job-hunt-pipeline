import contextlib
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path

import openpyxl
import pytest

import master_tracker

CLI = Path(__file__).resolve().parent.parent / "master_tracker.py"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "base_cv.tex"


def run(root: Path, *args: str) -> tuple[int, dict | list]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = master_tracker.main(["--root", str(root), *args])
    return code, json.loads(buf.getvalue() or "null")


def test_real_subprocess_smoke(root):
    proc = subprocess.run([sys.executable, str(CLI), "--root", str(root), "sync"],
                          capture_output=True, text=True, encoding="utf-8")
    assert proc.returncode == 0 and json.loads(proc.stdout) == {"edits": 0}


def write_json(path: Path, data) -> str:
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


@pytest.fixture()
def root(tmp_path):
    shutil.copy(FIXTURE, tmp_path / "Base_CV.tex")
    return tmp_path


CANDIDATES = [
    {"source": "career-ops", "company": "Acme AI", "role": "AI Engineer", "location": "Dubai",
     "url": "https://linkedin.com/jobs/view/1", "score_career_ops": 4.6, "fit_summary": "LLM + doc AI"},
    {"source": "gmail-alert", "company": "Beta FZ-LLC", "role": "ML Engineer", "location": "Dubai",
     "url": "https://beta.ae/jobs/2"},
]


@pytest.mark.slow
def test_full_flow(root):
    code, res = run(root, "ingest", "--file", write_json(root / "c.json", CANDIDATES))
    assert code == 0 and res["new"] == ["JOB-0001", "JOB-0002"]

    code, todo = run(root, "needs-scoring")
    assert [j["job_id"] for j in todo] == ["JOB-0002"]
    code, _ = run(root, "score", "--file", write_json(root / "s.json", [
        {"job_id": "JOB-0002", "score_career_ops": 3.1, "gaps": "Needs Arabic"}]))
    assert code == 0

    code, queue = run(root, "queue", "--limit", "5")
    assert [j["job_id"] for j in queue] == ["JOB-0001"]

    code, folder = run(root, "folder", "--job", "JOB-0001")
    folder = Path(folder["folder"])
    assert folder.name == "JOB-0001_acme-ai_ai-engineer" and folder.is_dir()

    base = (root / "Base_CV.tex").read_text(encoding="utf-8")
    tailored = folder / "cv_tailored.tex"
    tailored.write_text(base.replace("AI Engineer who ships", "AI Engineer who builds"), encoding="utf-8")
    (folder / "answers.md").write_text("## Notice period\nImmediate", encoding="utf-8")
    code, res = run(root, "prep", "--file", write_json(root / "p.json", {
        "job_id": "JOB-0001", "tailored_tex_path": str(tailored),
        "linkedin_name": "Jane", "linkedin_url": "https://linkedin.com/in/jane", "linkedin_note": "Hi Jane",
        "contacts": [{"name": "Bo", "title": "CTO", "email": "bo@acme.ai",
                      "email_subject": "Hi", "email_body": "Hello"}]}))
    assert code == 0, res
    assert res["cv_flag"] == "tailored"
    assert (folder / "cv.pdf").exists() and (folder / "launch.html").exists()

    code, res = run(root, "export")
    assert code == 0
    ws = openpyxl.load_workbook(res["workbook"])["Jobs"]
    statuses = [c.value for c in ws["P"][1:]]
    assert statuses == ["Ready to review"]

    code, res = run(root, "log-run", "--file", write_json(root / "r.json", {"found": 2, "new": 2}))
    assert code == 0
    code, seen = run(root, "seen", "--since-hours", "24")
    assert "linkedin:1" in seen


def test_sync_reads_back_edits(root):
    run(root, "ingest", "--file", write_json(root / "c.json", CANDIDATES[:1]))
    code, res = run(root, "export")
    wb = openpyxl.load_workbook(res["workbook"])
    wb["Jobs"]["P2"] = "Applied"
    wb.save(res["workbook"])
    code, res = run(root, "sync")
    assert code == 0 and res == {"edits": 1}
    code, res = run(root, "ingest", "--file", write_json(root / "c2.json", [
        {**CANDIDATES[0], "source": "wellfound", "url": "https://wellfound.com/jobs/9"}]))
    assert res["blocked"] == ["JOB-0001"]


def test_sync_without_workbook(root):
    assert run(root, "sync") == (0, {"edits": 0})


def test_missing_file_is_a_json_error(root):
    code, res = run(root, "ingest", "--file", str(root / "nope.json"))
    assert code == 1 and "error" in res


def test_bad_candidate_is_a_json_error(root):
    code, res = run(root, "ingest", "--file", write_json(root / "c.json", [{"source": "x"}]))
    assert code == 0 and "missing" in res["invalid"][0]["reason"]


def test_null_company_is_reported_not_a_crash(root):
    code, res = run(root, "ingest", "--file", write_json(root / "c.json", [{"source": "x", "company": None, "role": "AI"}]))
    assert code == 0 and res["invalid"]


def test_prep_unknown_job_is_error(root):
    code, res = run(root, "prep", "--file", write_json(root / "p.json", {"job_id": "JOB-0404"}))
    assert code == 1 and "error" in res


def test_export_keeps_an_edit_made_during_the_run(root):
    run(root, "ingest", "--file", write_json(root / "c.json", CANDIDATES[:1]))
    code, res = run(root, "export")
    wb = openpyxl.load_workbook(res["workbook"])
    wb["Jobs"]["P2"] = "Applied"          # the user edits while a run is between sync and export
    wb.save(res["workbook"])
    code, res = run(root, "export")
    assert code == 0 and res["synced_edits"] == 1
    assert openpyxl.load_workbook(res["workbook"])["Jobs"]["P2"].value == "Applied"
