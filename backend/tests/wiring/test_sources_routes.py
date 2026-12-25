"""The sources routes through the real app (guards, wiring, the real store)."""
import json

from sqlalchemy import insert, select

from contracts import tables
from tests.api_core.conftest import BASE


def creds(app):
    return {"X-App": "1", "Origin": BASE, "X-Access-Token": app.state.access_token, "Content-Type": "application/json"}


def seed_rows(app, n=3):
    with app.state.services.engine.begin() as conn:
        for i in range(n):
            conn.execute(insert(tables.sources).values(
                scope="seed", seed_id=f"s{i}", name=f"Source {i}", kind="ats_api", provider="greenhouse", tier=1,
                config=json.dumps({"entry": {"slug": f"s{i}"}, "location_policy": "standard"}), enabled=1, fail_count=i))


def test_list_patch_and_health_round_trip(real_app):
    app, client, _ = real_app
    seed_rows(app)
    listed = client.get("/api/sources", headers=creds(app)).json()
    assert len(listed) == 241 + 3  # the shipped seed (imported at start) plus the three rows above
    mine = sorted((s for s in listed if s["name"].startswith("Source ")), key=lambda s: s["name"])
    assert [s["name"] for s in mine] == ["Source 0", "Source 1", "Source 2"] and mine[0]["config"]["entry"] == {"slug": "s0"}
    ids = [s["id"] for s in mine][:2]
    assert client.patch("/api/sources", json={"source_ids": ids, "enabled": False}, headers=creds(app)).json() == {"updated": 2}
    health = {h["name"]: h for h in client.get("/api/sources/health", headers=creds(app)).json()}
    assert health["Source 0"]["enabled"] is False and health["Source 2"]["enabled"] is True and health["Source 2"]["fail_count"] == 2
    assert client.patch("/api/sources", json={"source_ids": [], "enabled": True}, headers=creds(app)).status_code == 422


def test_custom_sources_are_validated_and_capped(real_app):
    app, client, _ = real_app
    made = client.post("/api/sources/custom", headers=creds(app), json={
        "name": "My ATS", "kind": "ats_api", "provider": "greenhouse", "entry": {"slug": "mine"}})
    assert made.status_code == 201 and made.json()["scope"] == "custom" and made.json()["user_modified"] is True
    assert client.post("/api/sources/custom", headers=creds(app), json={
        "name": "x", "kind": "ats_api", "provider": "Bad Provider!", "entry": {}}).status_code == 422
    assert client.post("/api/sources/custom", headers=creds(app), json={
        "name": "big", "kind": "rss", "provider": "rss", "entry": {"url": "https://feeds.example.com/" + "a" * 3000}}).status_code == 422


def test_add_url_queues_a_detect_task_and_fetches_nothing(real_app):
    app, client, _ = real_app
    response = client.post("/api/sources/add-url", headers=creds(app), json={"url": "https://boards.greenhouse.io/acme", "name": "Acme"})
    assert response.status_code == 202
    with app.state.services.engine.connect() as conn:
        task = conn.execute(select(tables.tasks).where(tables.tasks.c.id == response.json()["task_id"])).one()
    assert task.kind == "detect_source" and json.loads(task.payload) == {"url": "https://boards.greenhouse.io/acme", "name": "Acme"}
    for bad in ("http://boards.greenhouse.io/acme", "javascript:alert(1)", "not a url"):
        assert client.post("/api/sources/add-url", headers=creds(app), json={"url": bad}).status_code == 422, bad


def test_custom_sources_with_a_private_address_or_absurd_nesting_are_refused_and_not_stored(real_app):
    app, client, _ = real_app
    for entry in ({"careers_url": "https://169.254.169.254/latest/meta-data/"}, {"rss": {"url": "http://feeds.example.com/x"}}):
        response = client.post("/api/sources/custom", headers=creds(app), json={
            "name": "bad", "kind": "careers_page", "provider": "html-list", "entry": entry})
        assert response.status_code == 422 and "169.254" not in response.text
    nested = '{"name": "deep", "kind": "rss", "provider": "rss", "entry": {"x": %s}}' % ("[" * 990 + "]" * 990)
    assert client.post("/api/sources/custom", headers=creds(app), content=nested).status_code == 422
    assert all(s["name"] not in ("bad", "deep") for s in client.get("/api/sources", headers=creds(app)).json())


def test_source_ids_outside_the_database_range_are_refused(real_app):
    app, client, _ = real_app
    for bad in (2**70, 2**63, 0, -1):
        response = client.patch("/api/sources", json={"source_ids": [1, bad], "enabled": False}, headers=creds(app))
        assert response.status_code == 422, bad
    assert client.patch("/api/sources", json={"source_ids": [2**63 - 1], "enabled": False}, headers=creds(app)).json() == {"updated": 0}
