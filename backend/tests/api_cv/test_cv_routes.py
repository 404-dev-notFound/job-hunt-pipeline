import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest
from contracts import api_models as api
from contracts import models
from contracts.api_models import DocumentCreate
from contracts.api_stub import MODELS
from contracts.endpoints import ENDPOINTS
from contracts.models import FactCard, GuardCheck, GuardReport, TaskKind
from contracts.tables import create_test_engine
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jhp.api.routers import cv as cv_router
from jhp.cv.deps import CvApiServices, get_services
from jhp.cv.documents import BlobStore, DocumentStore
from jhp.cv.facts import FactStore
from jhp.cv.tasks import TaskQueue
from tests.cv.fakes import FakeJobs, FakeProfile
from tests.cv.sample_tex import sample_cv

NOW = datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc)
FIXTURES = Path(__file__).resolve().parents[2] / "contracts" / "fixtures"
JOB = models.Job(job_id="J-0042", status="Ready to review", company="Acme", role="Engineer", created_at=NOW)


@pytest.fixture
def world(tmp_path):
    engine = create_test_engine(tmp_path / "t.sqlite")
    jobs = FakeJobs({})
    jobs.jobs = {"J-0042": JOB}
    services = CvApiServices(facts=FactStore(engine), docs=DocumentStore(engine, lambda: NOW), blobs=BlobStore(tmp_path / "d", tmp_path / "w"),
                             profile=FakeProfile(), jobs=jobs, job_reader=jobs, tasks=TaskQueue(engine, lambda: NOW), now=lambda: NOW)
    app = FastAPI()
    app.include_router(cv_router.router)
    app.dependency_overrides[get_services] = lambda: services
    return TestClient(app), services, engine


def upload(client, name, data, ctype="application/octet-stream"):
    return client.post("/api/cv/upload", files={"file": (name, data, ctype)})


def test_route_table_matches_contract():
    mine = {(e.method, e.path) for e in ENDPOINTS if e.owner == "WP5" and not e.planned}
    have = {(m, r.path) for r in cv_router.router.routes for m in r.methods}
    assert mine <= have and have <= mine
    for method, path in mine:
        route = next(r for r in cv_router.router.routes if r.path == path and method in r.methods)
        assert route.status_code == MODELS[(method, path)][2] or (route.status_code is None and MODELS[(method, path)][2] == 200)


def test_upload_tex_stores_document_queues_task_and_sets_base(world):
    client, svc, engine = world
    res = upload(client, "My CV.tex", sample_cv().encode())
    assert res.status_code == 202
    body = api.CvUploadAccepted.model_validate(res.json())
    row = svc.docs.get(body.document_id)
    assert row.kind == "base_cv_tex" and row.path.startswith("blobs/cv/") and "my-cv" in row.path
    assert svc.profile.get().base_cv_document_id == body.document_id
    from sqlalchemy import text
    with engine.connect() as conn:
        task = conn.execute(text("select kind, payload, status from tasks where id=:i"), {"i": body.task_id}).one()
    assert task.kind == TaskKind.PARSE_CV.value and json.loads(task.payload) == {"document_id": body.document_id} and task.status == "queued"


@pytest.mark.parametrize(("name", "data", "status"), [
    ("cv.exe", b"MZ", 415), ("cv", b"x", 415), ("cv.pdf", b"not pdf", 422), ("cv.docx", b"nope", 422), ("cv.pdf", b"", 422),
    ("cv.tex", b"\\documentclass{article}\\begin{document}\\write18{id}\\end{document}", 422),
    ("cv.tex", b"\\documentclass{article}\\begin{document}no bullets\\end{document}", 422),
    ("../../x.tex", b"nothing", 422), ("cv.pdf", b"%PDF-" + b"0" * (5 * 1024 * 1024), 413),
])
def test_upload_rejections(world, name, data, status):
    client, svc, _ = world
    assert upload(client, name, data).status_code == status
    assert svc.profile.get().base_cv_document_id is None


def test_6mb_upload_rejected(world):
    assert upload(world[0], "cv.pdf", b"%PDF-" + b"0" * (6 * 1024 * 1024)).status_code == 413


def test_path_traversal_filename_cannot_escape(world):
    client, svc, _ = world
    res = upload(client, "../../../etc/evil.tex", sample_cv().encode())
    assert res.status_code == 202
    assert ".." not in svc.docs.get(res.json()["document_id"]).path


def test_pdf_upload_then_facts_confirm_all_bootstraps_tex(world):
    client, svc, _ = world
    pdf = upload(client, "cv.pdf", b"%PDF-1.4 x").json()["document_id"]
    svc.facts.add_many([
        FactCard(kind="contact", data={"name": "Alex Rivera", "email": "alex.rivera@example.com"}, status="unverified", provenance="cv_quote", ord=0),
        FactCard(kind="experience", data={"employer": "Northwind", "title": "Data Engineer", "start": "2022-01"}, status="unverified", provenance="cv_quote", ord=1),
        FactCard(kind="bullet", data={"text": "Cut failed runs by 35%.", "employer": "Northwind"}, status="unverified", provenance="cv_quote", ord=2),
        FactCard(kind="skill", data={"name": "Rust"}, status="unverified", provenance="derived_unverified", ord=3),
    ])
    assert client.get("/api/cv/base").json()["kind"] == "cv_upload"
    res = client.post("/api/facts/confirm-all")
    assert api.ConfirmAllResult.model_validate(res.json()).confirmed == 3
    base = api.BaseCvInfo.model_validate(client.get("/api/cv/base").json())
    assert base.kind == "base_cv_tex" and base.bootstrap and base.slots >= 1 and base.document_id != pdf
    assert [c["status"] for c in client.get("/api/facts").json()] == ["confirmed", "confirmed", "confirmed", "unverified"]


def test_facts_list_patch_and_errors(world):
    client, svc, _ = world
    ids = svc.facts.add_many([
        FactCard(kind="skill", data={"name": "Kafka"}, source_quote="Kafka", status="unverified", provenance="cv_quote", ord=0),
        FactCard(kind="skill", data={"name": "x"}, status="unverified", provenance="user_cannot_confirm", ord=1),
    ])
    listed = [FactCard.model_validate(c) for c in client.get("/api/facts").json()]
    assert [c.id for c in listed] == ids
    patched = client.patch(f"/api/facts/{ids[0]}", json={"data": {"name": "Kafka", "years": 3}, "status": "confirmed"})
    card = FactCard.model_validate(patched.json())
    assert card.status == "confirmed" and card.provenance == "user_typed" and card.data["years"] == 3 and card.confirmed_at == NOW
    assert client.patch(f"/api/facts/{ids[1]}", json={"status": "confirmed"}).status_code == 409
    assert client.patch("/api/facts/999", json={"status": "confirmed"}).status_code == 404
    assert client.patch(f"/api/facts/{ids[0]}", json={"data": {"Bad Key": "x"}}).status_code == 422
    assert client.patch(f"/api/facts/{ids[0]}", json={"provenance": "cv_quote"}).status_code == 422  # server-owned fields are refused
    assert client.patch("/api/facts/0", json={}).status_code == 422


def test_base_diff_guard_report_and_reviewed(world):
    client, svc, _ = world
    assert client.get("/api/cv/base").status_code == 404
    assert client.get("/api/jobs/J-0042/cv/diff").status_code == 404
    assert client.get("/api/jobs/J-0042/guard-report").status_code == 404
    base_id = upload(client, "base.tex", sample_cv().encode()).json()["document_id"]
    base_info = api.BaseCvInfo.model_validate(client.get("/api/cv/base").json())
    assert base_info.slots > 5 and base_info.file_name.endswith("base.tex") and not base_info.bootstrap
    tailored = sample_cv().replace("Wrote runbooks and trained three analysts on the new warehouse models.", "Trained three analysts.")
    sha, size = svc.blobs.write("applications/J-0042-acme-engineer/cv.tex", tailored.encode())
    report = GuardReport(ok=True, fallbacks=1, checks=[GuardCheck(code="bullet_fallback", severity="warn", message="m", slot_id="exp-0-b1")])
    doc = svc.docs.add(DocumentCreate(job_id="J-0042", kind="tailored_tex", path="applications/J-0042-acme-engineer/cv.tex", sha256=sha, size=size,
                                      mime="application/x-tex", guard_report=report))
    diff = api.CvDiff.model_validate(client.get("/api/jobs/J-0042/cv/diff").json())
    assert diff.base_document_id == base_id and diff.tailored_document_id == doc and not diff.base_used
    assert {c.kind for c in diff.changes} == {"bullet"} and any(c.after == "Trained three analysts." for c in diff.changes)
    assert GuardReport.model_validate(client.get("/api/jobs/J-0042/guard-report").json()) == report
    reviewed = client.post("/api/jobs/J-0042/reviewed")
    assert models.Job.model_validate(reviewed.json()).job_id == "J-0042" and svc.jobs.reviewed == [("J-0042", NOW)]
    assert client.post("/api/jobs/J-9999/reviewed").status_code == 404
    assert client.get("/api/jobs/bad/cv/diff").status_code == 422


def test_base_used_diff_has_no_tailored_document(world):
    client, svc, _ = world
    upload(client, "base.tex", sample_cv().encode())
    sha, size = svc.blobs.write("applications/J-0042-acme-engineer/cv.tex", sample_cv().encode())
    svc.docs.add(DocumentCreate(job_id="J-0042", kind="tailored_tex", path="applications/J-0042-acme-engineer/cv.tex", sha256=sha, size=size,
                                mime="application/x-tex", guard_report=GuardReport(ok=False, base_used=True)))
    diff = api.CvDiff.model_validate(client.get("/api/jobs/J-0042/cv/diff").json())
    assert diff.base_used and diff.tailored_document_id is None and diff.changes == []


def test_unconfigured_service_is_503():
    app = FastAPI()
    app.include_router(cv_router.router)
    assert TestClient(app).get("/api/facts").status_code == 503


def test_fixtures_validate_against_models():
    for model, name in ((FactCard, "fact_card"), (api.BaseCvInfo, "base_cv_info"), (api.CvDiff, "cv_diff"), (GuardReport, "guard_report"),
                        (api.ConfirmAllResult, "confirm_all_result"), (api.CvUploadAccepted, "cv_upload_accepted")):
        model.model_validate(json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8")))


def test_docx_magic_accepted(world):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", "<x/>")
    assert upload(world[0], "cv.docx", buf.getvalue()).status_code == 202


def test_upload_scans_tex_for_dangerous_macros_even_when_it_has_bullets(world):
    client, svc, _ = world
    evil = sample_cv().replace("\\begin{document}", "\\write18{id}\n\\begin{document}")
    assert "\\resumeItem{" in evil
    res = upload(client, "cv.tex", evil.encode())
    assert res.status_code == 422 and "not allowed" in res.json()["detail"]
    assert svc.profile.get().base_cv_document_id is None and svc.docs.latest("base_cv_tex") is None


# PDF/DOCX users who check their facts one by one get the same base .tex as `confirm-all` builds.
def pdf_user_with_facts(world, extra=()):
    client, svc, _ = world
    upload(client, "cv.pdf", b"%PDF-1.4 x")
    ids = svc.facts.add_many([
        FactCard(kind="contact", data={"name": "Alex Rivera", "email": "alex.rivera@example.com"}, status="unverified", provenance="cv_quote", ord=0),
        FactCard(kind="experience", data={"employer": "Northwind", "title": "Data Engineer"}, status="unverified", provenance="cv_quote", ord=1),
        FactCard(kind="bullet", data={"text": "Cut failed runs by 35%.", "employer": "Northwind"}, status="unverified", provenance="cv_quote", ord=2),
        *extra,
    ])
    return client, svc, ids


def set_status(client, fact_id, status):
    res = client.patch(f"/api/facts/{fact_id}", json={"status": status})
    assert res.status_code == 200, res.text


def base_info(client):
    return api.BaseCvInfo.model_validate(client.get("/api/cv/base").json())


def base_tex(world):
    _, svc, _ = world
    return svc.blobs.read(svc.docs.get(svc.profile.get().base_cv_document_id).path).decode()


@pytest.mark.parametrize("last", ["confirmed", "rejected"])
def test_checking_the_last_fact_one_by_one_builds_the_base_tex(world, last):
    client, _, ids = pdf_user_with_facts(world)
    for fact_id in ids[:2]:
        set_status(client, fact_id, "confirmed")
        assert base_info(client).kind == "cv_upload"  # facts are left to check
    set_status(client, ids[2], last)
    assert base_info(client).kind == "base_cv_tex" and base_info(client).bootstrap
    assert ("Cut failed runs" in base_tex(world)) == (last == "confirmed")


def test_a_fact_that_cannot_be_confirmed_does_not_hold_the_base_tex_back(world):
    client, _, ids = pdf_user_with_facts(world, [
        FactCard(kind="skill", data={"name": "x"}, status="unverified", provenance="user_cannot_confirm", ord=3)])
    for fact_id in ids[:3]:
        set_status(client, fact_id, "confirmed")
    assert base_info(client).bootstrap


def test_a_later_change_to_a_confirmed_fact_updates_the_generated_base_only(world):
    client, svc, ids = pdf_user_with_facts(world, [
        FactCard(kind="skill", data={"name": "Rust"}, status="unverified", provenance="derived_unverified", ord=3)])
    client.post("/api/facts/confirm-all")
    built = base_info(client).document_id
    set_status(client, ids[2], "rejected")  # one fact is still unchecked, but a rejected claim must leave the CV
    assert base_info(client).document_id != built and "Cut failed runs" not in base_tex(world)
    built = base_info(client).document_id
    set_status(client, ids[3], "rejected")  # was never in the CV: nothing to rebuild
    set_status(client, ids[0], "confirmed")  # already confirmed
    assert base_info(client).document_id == built


def test_an_uploaded_tex_named_bootstrap_is_never_replaced(world):
    client, svc, ids = pdf_user_with_facts(world)
    own = upload(client, "my-bootstrap.tex", sample_cv().encode()).json()["document_id"]
    for fact_id in ids:
        set_status(client, fact_id, "confirmed")
    client.post("/api/facts/confirm-all")
    assert base_info(client).document_id == own and not base_info(client).bootstrap
