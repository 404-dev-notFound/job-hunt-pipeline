"""HTTP layer of WP8: the wizard, profile and template routes, error shapes, and the key-never-echoed canary."""
from __future__ import annotations

import logging

import pytest

from contracts.models import AiSettings
from jhp.api.app import create_app
from jhp.onboarding import deps
from jhp.onboarding.privacy import PRIVACY_VERSION
from tests.guarded_client import guarded_client

from .conftest import CANARY_KEY

PRIVACY = {"acknowledged": True, "version": PRIVACY_VERSION}


@pytest.fixture
def client(h):
    app = create_app()
    app.dependency_overrides[deps.get_service] = lambda: h.service
    return guarded_client(app)


def wizard_body(step=0, completed=(), **data):
    return {"step": step, "completed_steps": list(completed), "data": data}


def test_routes_are_discovered_and_owned_by_wp8(client):
    assert client.get("/api/wizard").status_code == 200
    assert client.get("/api/profile").status_code == 200
    assert client.get("/api/templates").status_code == 200


def test_unwired_service_answers_503_not_a_traceback():
    app = create_app()
    response = guarded_client(app).get("/api/wizard")
    assert response.status_code == 503


def test_get_wizard_starts_at_zero(client):
    assert client.get("/api/wizard").json() == {"step": 0, "completed_steps": [], "data": {}}


def test_put_wizard_saves_and_get_resumes(client, h):
    saved = client.put("/api/wizard", json=wizard_body(0, [0], privacy=PRIVACY))
    assert saved.status_code == 200
    assert client.get("/api/wizard").json() == saved.json()
    assert h.settings.get().privacy_ack_version == PRIVACY_VERSION


def test_put_wizard_422_lists_locations_and_messages_only(client):
    response = client.put("/api/wizard", json=wizard_body(1))
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail and all(set(item) == {"loc", "msg"} for item in detail)


def test_key_in_wizard_data_is_rejected_and_never_echoed(client, h, caplog):
    h.acknowledge()
    caplog.set_level(logging.DEBUG)
    response = client.put(
        "/api/wizard", json=wizard_body(1, [0], privacy=PRIVACY, ai={"provider": "anthropic", "api_key": CANARY_KEY})
    )
    assert response.status_code == 422
    assert CANARY_KEY not in response.text
    assert CANARY_KEY not in caplog.text
    assert CANARY_KEY not in client.get("/api/wizard").text


def test_malformed_body_does_not_echo_it_either(client):
    for body in ({"step": CANARY_KEY, "completed_steps": [], "data": {}}, {"step": 0, "completed_steps": [], "data": CANARY_KEY}):
        response = client.put("/api/wizard", json=body)
        assert response.status_code == 422
        assert CANARY_KEY not in response.text


def test_stored_key_never_appears_in_any_wizard_response(client, h):
    h.acknowledge()
    responses = [client.get("/api/wizard"), client.post("/api/wizard/test-ai"), client.get("/api/wizard"),
                 client.get("/api/profile"), client.get("/api/templates")]
    assert all(r.status_code in (200, 202) for r in responses)
    assert all(CANARY_KEY not in r.text for r in responses)
    assert CANARY_KEY not in repr(h.tasks.tasks)


def test_test_ai_is_202_with_task_ref(client, h):
    h.acknowledge()
    response = client.post("/api/wizard/test-ai")
    assert response.status_code == 202 and response.json() == {"task_id": 1}


def test_test_ai_before_privacy_ack_is_409(client):
    response = client.post("/api/wizard/test-ai")
    assert response.status_code == 409
    assert response.json()["detail"] == {"reasons": ["privacy_not_acknowledged"]}


def test_test_apollo_without_key_is_409(client, h):
    h.acknowledge()
    assert client.post("/api/wizard/test-apollo").json()["detail"] == {"reasons": ["no_key_saved"]}


def test_enable_schedule_gate_is_409_with_reasons(client, h):
    h.acknowledge()
    h.settings.update_section("ai", AiSettings(status="untested").model_dump(mode="json"))
    body = wizard_body(
        9, [0, 4, 5, 6], privacy=PRIVACY, ai={"provider": "anthropic"}, hunt={"template_id": "ai-ml"},
        schedule={"slot_times": ["09:30"], "tz": "UTC"}, sources={}, enable={"enable_schedule": True},
    )
    response = client.put("/api/wizard", json=body)
    assert response.status_code == 409
    assert "ai_key_not_ok" in response.json()["detail"]["reasons"]
    assert h.schedule.applied == []


def test_templates_list_matches_the_contract(client):
    items = client.get("/api/templates").json()
    assert items[0]["id"] == "ai-ml" and items[-1]["id"] == "other"
    assert {"id", "name", "description", "role_families", "target_titles", "include_keywords", "exclude_keywords"} <= set(items[0])
    assert "gates" not in items[0]


def test_profile_round_trip_and_version(client):
    body = {"template_id": "data", "target_titles": ["  Data Analyst ", "data analyst", ""], "target_locations": ["Dubai"]}
    first = client.put("/api/profile", json=body)
    assert first.status_code == 200
    assert first.json()["target_titles"] == ["Data Analyst"]
    assert client.get("/api/profile").json() == first.json()
    second = client.put("/api/profile", json={**body, "headline": "Analyst"})
    assert second.json()["version"] == first.json()["version"] + 1


def test_profile_client_cannot_set_server_owned_fields(client):
    for extra in ({"version": 99}, {"base_cv_document_id": 5}, {"id": 1}):
        response = client.put("/api/profile", json={"target_titles": ["x"], **extra})
        assert response.status_code == 422
    assert client.get("/api/profile").json()["base_cv_document_id"] is None
    assert client.get("/api/profile").json()["version"] == 1


def test_profile_rejects_unknown_template_and_bad_values_without_echo(client):
    response = client.put("/api/profile", json={"template_id": CANARY_KEY})
    assert response.status_code == 422 and CANARY_KEY not in response.text
    response = client.put("/api/profile", json={"headline": "<script>alert(1)</script>"})
    assert response.status_code == 422 and "alert" not in response.text
    assert client.put("/api/profile", json={"rubric_weights": {"skills_match": -1}}).status_code == 422
    assert client.put("/api/profile", json={"min_score": 9}).status_code == 422
