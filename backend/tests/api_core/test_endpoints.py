import json
import os

import pytest

from contracts import CONTRACT_VERSION
from contracts.api_models import Contact, DocumentCreate, JobsPage, NetworkLogEntry, StatusEvent, TimeInfo, VersionInfo
from contracts.endpoints import ENDPOINTS
from contracts.models import Health, Job, SecretInfo, Settings
from jhp import __version__
from tests.api_core.conftest import NOW, add_job

PLAIN = "sk-ant-api03-SECRETSECRETSECRET-wxyz"


# ------------------------------------------------------------------ contract conformance

def _openapi():
    from contracts.api_stub import build_openapi
    return build_openapi()


def test_every_owned_endpoint_is_routed_with_the_contract_status(env):
    spec = _openapi()
    from jhp.api.app import discover_routers
    routes = {(m, r.path): r for router in discover_routers() for r in router.routes for m in r.methods}
    for endpoint in (e for e in ENDPOINTS if e.owner == "WP1" and not e.planned):
        route = routes.get((endpoint.method, endpoint.path))
        assert route is not None, f"{endpoint.method} {endpoint.path} is not implemented"
        contract_status = {int(code) for code in spec["paths"][endpoint.path][endpoint.method.lower()]["responses"]
                           if code != "422" and int(code) < 300}
        assert (route.status_code or 200) in contract_status, endpoint


# ------------------------------------------------------------------ system

def test_health_time_version(env):
    assert Health.model_validate(env.bare.get("/healthz").json()).version == __version__
    time_info = TimeInfo.model_validate(env.client.get("/api/time").json())
    assert time_info.tz == "UTC" and time_info.utc_offset_minutes == 0
    version = VersionInfo.model_validate(env.client.get("/api/version").json())
    assert version.contract_version == CONTRACT_VERSION and version.app_version == __version__


def test_time_follows_the_schedule_zone(env):
    with env.services.engine.begin() as conn:
        conn.exec_driver_sql("INSERT INTO schedule(id, tz) VALUES (1, 'Asia/Dubai')")
    info = TimeInfo.model_validate(env.client.get("/api/time").json())
    assert (info.tz, info.utc_offset_minutes) == ("Asia/Dubai", 240)
    with env.services.engine.begin() as conn:
        conn.exec_driver_sql("UPDATE schedule SET tz='Not/AZone'")
    assert env.client.get("/api/time").json()["tz"] == "UTC"


def test_session_login_sets_httponly_cookie_and_logout_clears(env):
    assert env.bare.post("/api/session", json={"token": "jhp_at_" + "z" * 43},
                         headers={"X-App": "1", "Origin": "http://127.0.0.1:8765"}).status_code == 401
    ok = env.bare.post("/api/session", json={"token": env.token}, headers={"X-App": "1", "Origin": "http://127.0.0.1:8765"})
    assert ok.status_code == 204
    cookie = ok.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Path=/" in cookie
    assert env.bare.get("/api/jobs").status_code == 200  # the cookie jar now authorises
    assert env.bare.post("/api/session", json={"token": env.token}).status_code == 403  # still CSRF guarded
    out = env.client.delete("/api/session")
    assert out.status_code == 204 and "Max-Age=0" in out.headers["set-cookie"]


# ------------------------------------------------------------------ settings

def test_settings_round_trip_and_defaults(env):
    default = Settings.model_validate(env.client.get("/api/settings").json())
    assert default.ai.provider == "anthropic" and default.privacy_ack_version is None
    body = {"privacy_ack_version": "1", "ai": {"provider": "gemini", "quality_opus": True}, "ui": {"theme": "dark"},
            "sources_tiers": {"t2": True}, "apollo": {"enabled": True, "credits_per_run": 5}}
    saved = Settings.model_validate(env.client.put("/api/settings", json=body).json())
    assert saved.ai.provider == "gemini" and saved.sources_tiers.t2 and saved.apollo.credits_per_run == 5
    assert saved.ack_at is not None and saved.ui == {"theme": "dark"}
    assert Settings.model_validate(env.client.get("/api/settings").json()) == saved


@pytest.mark.parametrize("forged", [
    {"ack_at": "2020-01-01T00:00:00Z"}, {"ai": {"status": "ok"}}, {"wizard": {"step": 9}},
])
def test_put_settings_rejects_server_owned_fields(env, forged):
    before = env.client.get("/api/settings").json()
    response = env.client.put("/api/settings", json=forged)
    assert response.status_code == 422
    assert env.client.get("/api/settings").json() == before


def test_put_settings_keeps_wizard_and_key_status(env):
    env.services.settings.update_section("wizard", {"step": 5})
    env.services.settings.update_section("ai", {"status": "ok"})
    saved = env.client.put("/api/settings", json={"ui": {"a": 1}}).json()
    assert saved["wizard"]["step"] == 5 and saved["ai"]["status"] == "ok"


def test_validation_errors_never_echo_the_input(env):
    response = env.client.put("/api/settings", json={"ai": {"caps": {"usd_per_run": "sk-ant-LEAKED-VALUE-123456"}}})
    assert response.status_code == 422
    assert "LEAKED" not in response.text and "input" not in response.json()["detail"][0]


def test_oversized_settings_section_422(env):
    assert env.client.put("/api/settings", json={"ui": {"x": "a" * 70000}}).status_code == 422


# ------------------------------------------------------------------ secrets

def test_secrets_never_return_plaintext_and_only_last4(env):
    put = env.client.put("/api/secrets/ai:anthropic", json={"value": PLAIN})
    assert put.status_code == 200
    info = SecretInfo.model_validate(put.json())
    assert (info.name, info.last4, info.status) == ("ai:anthropic", "wxyz", "untested")
    listing = env.client.get("/api/secrets")
    assert PLAIN not in put.text and PLAIN not in listing.text and "SECRETSECRET" not in listing.text
    assert [SecretInfo.model_validate(i).name for i in listing.json()] == ["ai:anthropic"]
    assert env.services.secrets.get("ai:anthropic") == PLAIN


def test_secret_value_is_not_logged_or_in_the_event_log(env, caplog):
    caplog.set_level("DEBUG")
    env.client.put("/api/secrets/apollo", json={"value": PLAIN})
    assert PLAIN not in caplog.text
    with env.services.engine.connect() as conn:
        assert PLAIN not in str(conn.exec_driver_sql("SELECT * FROM event_log").fetchall())


@pytest.mark.parametrize("value", ["", "   ", "line1\nline2", "tab\there-is-long-enough"])
def test_bad_secret_values_422_without_echo(env, value):
    response = env.client.put("/api/secrets/apollo", json={"value": value})
    assert response.status_code == 422 and "line1" not in response.text


def test_unknown_secret_name_422_and_delete(env):
    assert env.client.put("/api/secrets/not-a-secret", json={"value": "abc"}).status_code == 422
    env.client.put("/api/secrets/apollo", json={"value": PLAIN})
    assert env.client.delete("/api/secrets/apollo").status_code == 204
    assert env.client.delete("/api/secrets/apollo").status_code == 204
    assert env.client.get("/api/secrets").json() == []


def test_overwriting_a_secret_resets_its_status(env):
    env.client.put("/api/secrets/apollo", json={"value": PLAIN})
    env.services.secrets.set_status("apollo", "ok", NOW)
    assert env.client.get("/api/secrets").json()[0]["status"] == "ok"
    env.client.put("/api/secrets/apollo", json={"value": PLAIN + "1"})
    assert env.client.get("/api/secrets").json()[0]["status"] == "untested"


# ------------------------------------------------------------------ jobs

def test_jobs_list_filters_and_detail(env):
    first, second = add_job(env.services, 1), add_job(env.services, 2, role="Designer", role_key="designer")
    env.services.jobs.set_score(first, 4.5, "great", None)
    page = JobsPage.model_validate(env.client.get("/api/jobs").json())
    assert page.total == 2 and {j.job_id for j in page.items} == {first, second}
    assert env.client.get("/api/jobs", params={"min_score": 4}).json()["total"] == 1
    assert env.client.get("/api/jobs", params={"q": "design"}).json()["items"][0]["job_id"] == second
    assert env.client.get("/api/jobs", params={"status": "Needs scoring", "page": 2, "limit": 1}).json()["items"][0]["job_id"]
    detail = Job.model_validate(env.client.get(f"/api/jobs/{first}").json())
    assert detail.score_5 == 4.5 and detail.fit_summary == "great"


@pytest.mark.parametrize("params", [{"status": "Nope"}, {"min_score": 9}, {"page": 0}, {"limit": 101}, {"q": "x" * 201}])
def test_jobs_list_validates_query(env, params):
    assert env.client.get("/api/jobs", params=params).status_code == 422


def test_job_detail_404_and_bad_id(env):
    assert env.client.get("/api/jobs/J-9999").status_code == 404
    assert env.client.get("/api/jobs/bad").status_code == 422
    assert env.client.get("/api/jobs/J-1;DROP").status_code == 422


def test_patch_job_user_status_notes_dates_and_events(env):
    job_id = add_job(env.services)
    patched = Job.model_validate(env.client.patch(f"/api/jobs/{job_id}", json={
        "status": "Applied", "notes": "sent", "follow_up_due": "2026-12-20"}).json())
    assert patched.status == "Applied" and patched.notes == "sent" and patched.applied_at is not None
    events = [StatusEvent.model_validate(e) for e in env.client.get(f"/api/jobs/{job_id}/events").json()]
    assert [(e.from_status, e.to_status, e.source) for e in events] == [
        (None, "Needs scoring", "system"), ("Needs scoring", "Applied", "user")]


@pytest.mark.parametrize("body", [{"status": "Queued"}, {"status": "Ready to review"}, {"job_id": "J-0002"}, {"notes": "x" * 10001}])
def test_patch_job_refuses_non_user_fields_and_statuses(env, body):
    job_id = add_job(env.services)
    assert env.client.patch(f"/api/jobs/{job_id}", json=body).status_code == 422


def test_patch_cannot_be_overwritten_by_system_afterwards(env):
    job_id = add_job(env.services)
    env.client.patch(f"/api/jobs/{job_id}", json={"status": "Skipped"})
    assert env.services.jobs.set_status(job_id, "Queued", "system") is False
    assert env.client.get(f"/api/jobs/{job_id}").json()["status"] == "Skipped"


def test_patch_and_events_unknown_job_404(env):
    assert env.client.patch("/api/jobs/J-9999", json={"notes": "x"}).status_code == 404
    assert env.client.get("/api/jobs/J-9999/events").status_code == 404
    assert env.client.get("/api/jobs/J-9999/documents").status_code == 404


# ------------------------------------------------------------------ contacts

def test_contacts_create_limit_delete(env):
    job_id = add_job(env.services)
    created = Contact.model_validate(env.client.post(f"/api/jobs/{job_id}/contacts", json={
        "name": "Pat Example", "title": "Recruiter", "email": "pat@example.com"}).json())
    assert created.source == "manual" and created.job_id == job_id
    assert env.client.post(f"/api/jobs/{job_id}/contacts", json={"name": "Sam Example"}).status_code == 201
    assert env.client.post(f"/api/jobs/{job_id}/contacts", json={"name": "Third Person"}).status_code == 409
    assert env.client.delete(f"/api/contacts/{created.id}").status_code == 204
    assert env.client.delete(f"/api/contacts/{created.id}").status_code == 404
    assert env.client.post(f"/api/jobs/{job_id}/contacts", json={"name": "Third Person"}).status_code == 201


@pytest.mark.parametrize("body", [{"name": ""}, {"name": "A B", "email": "not-an-email"},
                                  {"name": "A B", "linkedin_url": "http://x.example"}, {"name": "A B", "x": 1}])
def test_contacts_validate_body(env, body):
    job_id = add_job(env.services)
    assert env.client.post(f"/api/jobs/{job_id}/contacts", json=body).status_code == 422


def test_contacts_unknown_job_404(env):
    assert env.client.post("/api/jobs/J-9999/contacts", json={"name": "Pat Example"}).status_code == 404


# ------------------------------------------------------------------ network log

def test_network_log_endpoint(env):
    from datetime import UTC, datetime
    env.services.network_log.append(datetime(2026, 12, 1, tzinfo=UTC), "worker", "api.example.net", "ai", "200", 12)
    entries = [NetworkLogEntry.model_validate(e) for e in env.client.get("/api/network-log").json()]
    assert [(e.host, e.purpose, e.bytes) for e in entries] == [("api.example.net", "ai", 12)]
    assert env.client.get("/api/network-log", params={"limit": 0}).status_code == 422


# ------------------------------------------------------------------ documents

def _add_doc(env, job_id, rel, data=b"hello", kind="tailored_tex"):
    path = env.config.workspace_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return env.services.documents.add(DocumentCreate(
        job_id=job_id, kind=kind, path=rel, sha256="a" * 64, size=len(data), mime="application/x-tex"))


def test_documents_list_and_download_as_attachment(env):
    job_id = add_job(env.services)
    doc_id = _add_doc(env, job_id, f"applications/{job_id}/cv.tex", b"\\documentclass{article}")
    listed = env.client.get(f"/api/jobs/{job_id}/documents").json()
    assert listed[0]["file_name"] == "cv.tex" and "path" not in listed[0]
    response = env.client.get(f"/api/documents/{doc_id}/download")
    assert response.status_code == 200 and response.content == b"\\documentclass{article}"
    assert response.headers["content-disposition"].startswith('attachment; filename="cv.tex"')
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-length"] == str(len(response.content))


def test_download_unknown_or_missing_file_404(env):
    job_id = add_job(env.services)
    assert env.client.get("/api/documents/99/download").status_code == 404
    doc_id = env.services.documents.add(DocumentCreate(
        job_id=job_id, kind="answers_md", path="applications/gone.md", sha256="b" * 64, size=1, mime="text/markdown"))
    assert env.client.get(f"/api/documents/{doc_id}/download").status_code == 404


def test_blobs_prefix_serves_from_the_data_dir_only(env):
    (env.config.blobs_dir / "exports").mkdir(parents=True)
    (env.config.blobs_dir / "exports" / "e.zip").write_bytes(b"PK")
    doc_id = env.services.documents.add(DocumentCreate(
        job_id=None, kind="export_zip", path="blobs/exports/e.zip", sha256="c" * 64, size=2, mime="application/zip"))
    assert env.client.get(f"/api/documents/{doc_id}/download").content == b"PK"
    # the database file is outside blobs/ and cannot be reached by any stored path
    for rel in ("app.sqlite", "blobs/../app.sqlite"):
        try:
            bad = env.services.documents.add(DocumentCreate(
                job_id=None, kind="export_zip", path=rel, sha256="c" * 64, size=2, mime="x"))
        except ValueError:
            continue
        assert env.client.get(f"/api/documents/{bad}/download").status_code == 404


@pytest.mark.skipif(os.name != "posix", reason="POSIX symlinks")
def test_symlink_escape_to_master_key_is_404(env):
    job_id = add_job(env.services)
    link = env.config.workspace_dir / "applications" / job_id
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(env.config.secrets_dir, target_is_directory=True)
    doc_id = env.services.documents.add(DocumentCreate(
        job_id=job_id, kind="answers_md", path=f"applications/{job_id}/master.key", sha256="d" * 64, size=32, mime="x"))
    response = env.client.get(f"/api/documents/{doc_id}/download")
    assert response.status_code == 404 and b"\x00" not in response.content[:0] and len(response.content) < 100
    file_link = env.config.workspace_dir / "key-link.md"
    file_link.symlink_to(env.config.master_key_file)
    doc2 = env.services.documents.add(DocumentCreate(
        job_id=job_id, kind="answers_md", path="key-link.md", sha256="d" * 64, size=32, mime="x"))
    assert env.client.get(f"/api/documents/{doc2}/download").status_code == 404


# ------------------------------------------------------------------ export and delete-everything are queued, not run inline

def test_export_queues_one_task(env):
    first = env.client.post("/api/export")
    second = env.client.post("/api/export")
    assert first.status_code == 202 and first.json() == second.json()
    with env.services.engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT kind, status FROM tasks").fetchall() == [("export", "queued")]


def test_delete_everything_requires_typed_confirmation(env):
    for body in ({}, {"confirm": "delete everything"}, {"confirm": "DELETE"}, {"confirm": "DELETE EVERYTHING", "x": 1}):
        assert env.client.post("/api/delete-everything", json=body).status_code == 422
    with env.services.engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT COUNT(*) FROM tasks").scalar() == 0
    ok = env.client.post("/api/delete-everything", json={"confirm": "DELETE EVERYTHING"})
    assert ok.status_code == 202 and ok.json()["task_id"] >= 1


def test_unexpected_errors_are_generic_500(env):
    env.app.state.services.jobs.get = lambda job_id: (_ for _ in ()).throw(RuntimeError("secret sk-ant-boom-boom-boom-1234"))
    response = env.client.get("/api/jobs/J-0001")
    assert response.status_code == 500 and "boom" not in response.text
    assert json.loads(response.text) == {"detail": "internal error"}
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'self'" in response.headers["content-security-policy"]


@pytest.mark.skipif(os.name != "posix", reason="POSIX symlinks")
def test_symlinked_blobs_dir_does_not_serve_the_key_file(env):
    env.config.data_dir.mkdir(parents=True, exist_ok=True)
    env.config.blobs_dir.symlink_to(env.config.secrets_dir, target_is_directory=True)
    doc_id = env.services.documents.add(DocumentCreate(
        job_id=None, kind="export_zip", path="blobs/master.key", sha256="e" * 64, size=32, mime="x"))
    response = env.client.get(f"/api/documents/{doc_id}/download")
    assert response.status_code == 404 and len(response.content) < 100


def test_session_login_token_is_a_secret_and_never_in_repr_or_error_bodies(env):
    from jhp.api.routers.system import SessionLogin
    login = SessionLogin(token="jhp_at_" + "q" * 43)
    assert "qqqq" not in repr(login) and "qqqq" not in str(login.model_dump())
    response = env.bare.post("/api/session", json={"token": "abc12345"}, headers={"X-App": "1", "Origin": "http://127.0.0.1:8765"})
    assert response.status_code == 422 and "abc12345" not in response.text


def test_prefixless_secret_never_reaches_logs_after_use(env, caplog):
    import logging
    value = "prefixless-key-ABCDEF-123456"
    env.client.put("/api/secrets/apollo", json={"value": value})
    caplog.set_level(logging.DEBUG)
    logging.getLogger("jhp.test").error("provider said: invalid key %s", value)
    from jhp.core.redaction import redact
    assert value not in redact(caplog.text)


def test_the_engine_dependency_refuses_before_the_app_started(tmp_path):
    from fastapi.testclient import TestClient

    from jhp.api.app import create_app
    from tests.api_core.conftest import BASE, make_env

    config, _ = make_env(tmp_path)
    app = create_app(config)
    client = TestClient(app, base_url=BASE, raise_server_exceptions=False)  # lifespan not entered: no engine, no token
    assert client.get("/api/tasks/1", headers={"X-Access-Token": "jhp_at_" + "x" * 43}).status_code == 401
    app.state.access_token = "jhp_at_" + "t" * 43
    response = client.get("/api/tasks/1", headers={"X-Access-Token": app.state.access_token})
    assert response.status_code == 503
