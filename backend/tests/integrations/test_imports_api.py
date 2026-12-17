from __future__ import annotations

from email.message import EmailMessage
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts import tables
from jhp.api.routers import imports as imports_router
from jhp.integrations.eml import MAX_EML_BYTES
from jhp.integrations.wiring import IntegrationServices

from .conftest import table_rows

SAMPLES = Path(__file__).parent / "samples"


@pytest.fixture
def client(engine, clock, secrets_store, settings_repo):
    app = FastAPI()
    app.include_router(imports_router.router)
    app.state.integration_services = IntegrationServices.create(engine, secrets_store, settings_repo, clock=clock)
    return TestClient(app)


def _eml(sender="jobalerts-noreply@linkedin.com", sample="linkedin_alert.html") -> bytes:
    msg = EmailMessage()
    msg["From"], msg["Subject"] = sender, "alert"
    msg.set_content("x")
    msg.add_alternative((SAMPLES / sample).read_text(encoding="utf-8"), subtype="html")
    return msg.as_bytes()


def test_import_eml_queues_postings_and_reports_rejects(client, engine):
    files = [("files", ("a.eml", _eml(), "message/rfc822")), ("files", ("b.eml", _eml("x@example.com"), "message/rfc822"))]
    response = client.post("/api/import/eml", files=files)
    assert response.status_code == 200
    body = response.json()
    assert body["accepted"] == 2 and body["rejected"] == 1
    assert len(table_rows(engine, tables.inbox)) == 2


def test_import_eml_without_files_is_422(client):
    assert client.post("/api/import/eml").status_code == 422


def test_import_eml_oversize_file_is_rejected_not_parsed(client):
    big = b"From: a@linkedin.com\r\n\r\n" + b"x" * (MAX_EML_BYTES + 10)
    response = client.post("/api/import/eml", files=[("files", ("big.eml", big, "message/rfc822"))])
    assert response.status_code == 413


def test_import_csv(client, engine):
    csv = b"title,company,url\nML Engineer,Acme,https://jobs.example.com/1\nBad,,\n"
    response = client.post("/api/import/csv", files={"file": ("jobs.csv", csv, "text/csv")})
    assert response.status_code == 200 and response.json()["accepted"] == 1 and response.json()["rejected"] == 1


def test_import_csv_oversize_is_413(client):
    response = client.post("/api/import/csv", files={"file": ("jobs.csv", b"a" * (2 * 1024 * 1024 + 5), "text/csv")})
    assert response.status_code == 413


def test_paste_text_and_url(client, engine):
    text = client.post("/api/paste", json={"text": "Title: Role\nCompany: Org"})
    assert text.status_code == 202 and text.json()["inbox_id"]
    url = client.post("/api/paste", json={"url": "https://jobs.example.com/acme/openings/1042"})
    assert url.status_code == 202 and url.json()["task_id"]
    assert table_rows(engine, tables.tasks)[0]["kind"] == "fetch_url"


@pytest.mark.parametrize("body", [
    {}, {"text": "a", "url": "https://jobs.example.com/1"}, {"url": "http://jobs.example.com/1"}, {"text": "<script>x</script>"},
    {"url": "https://127.0.0.1/admin"}, {"text": "   "},
])
def test_paste_rejects_bad_bodies(client, body):
    assert client.post("/api/paste", json=body).status_code == 422


def test_not_wired_is_503():
    app = FastAPI()
    app.include_router(imports_router.router)
    assert TestClient(app).post("/api/paste", json={"text": "x"}).status_code == 503
