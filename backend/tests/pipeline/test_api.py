import asyncio
import json
from datetime import datetime, timezone

import pytest
from sqlalchemy import insert

from contracts import tables
from contracts.api_models import SseFrame, SseRunFinished, SseRunStarted
from contracts.endpoints import ENDPOINTS
from jhp.api.app import create_app
from jhp.pipeline.api_deps import get_clock, get_engine
from jhp.pipeline.events import DbEventSink
from tests.guarded_client import TEST_TOKEN, guarded_client
from tests.pipeline.conftest import FakeClock

NOW = datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc)


@pytest.fixture
def client(engine):
    app = create_app()
    app.dependency_overrides[get_engine] = lambda: engine
    app.dependency_overrides[get_clock] = lambda: FakeClock(NOW)
    return guarded_client(app)


def test_wp6_endpoints_are_all_routed_not_stubbed(client):
    wp6 = [(e.method, e.path) for e in ENDPOINTS if e.owner == "WP6"]
    assert len(wp6) == 8
    for method, path in wp6:
        if path == "/api/events":
            continue
        url = path.replace("{id}", "1")
        response = client.request(method, url, json={} if method in ("POST", "PUT") else None)
        assert response.status_code != 501, (method, path)


def test_schedule_read_default_and_put_round_trip(client):
    assert client.get("/api/schedule").json()["enabled"] is False
    body = {"slot_times": ["09:30", "21:30"], "tz": "Asia/Dubai", "enabled": True, "paused_until": None,
            "catch_up_window_h": 8}
    saved = client.put("/api/schedule", json=body).json()
    assert saved["next_run_at"] == "2026-12-09T17:30:00Z" and saved["catch_up_window_h"] == 8
    assert client.get("/api/schedule").json() == saved


def test_schedule_rejects_bad_input(client):
    base = {"slot_times": ["09:30"], "tz": "Asia/Dubai", "enabled": True}
    assert client.put("/api/schedule", json={**base, "slot_times": ["25:61"]}).status_code == 422
    assert client.put("/api/schedule", json={**base, "tz": "Mars/Base"}).status_code == 422
    assert client.put("/api/schedule", json={**base, "extra": 1}).status_code == 422


def test_post_runs_queues_one_and_refuses_a_second(client):
    first = client.post("/api/runs", json={"dry_run": True})
    assert first.status_code == 202
    run = first.json()
    assert run["status"] == "queued" and run["dry_run"] is True and run["trigger"] == "manual"
    assert client.post("/api/runs", json={}).status_code == 409
    read = client.get(f"/api/runs/{run['id']}").json()
    assert {key: read[key] for key in run} == run and read["active"] is True and read["summary"].startswith("Waiting to start")
    assert [r["id"] for r in client.get("/api/runs").json()] == [run["id"]]


def test_runs_validation_and_missing(client):
    assert client.get("/api/runs/999").status_code == 404
    assert client.get("/api/runs/0").status_code == 404
    assert client.get(f"/api/runs/{2**70}").status_code == 404
    assert client.get("/api/runs/999/network").status_code == 404
    assert client.get("/api/runs/abc").status_code == 422
    assert client.get("/api/runs?limit=1000").status_code == 422
    assert client.post("/api/runs", json={"dry_run": "maybe"}).status_code == 422


def test_task_endpoint(client, engine):
    with engine.begin() as conn:
        conn.execute(insert(tables.tasks).values(kind="test_ai_key", payload='{"provider": "anthropic"}',
                                                 status="succeeded", result='{"ok": true}',
                                                 created_at="2026-12-09T06:00:00Z", finished_at="2026-12-09T06:00:03Z"))
    body = client.get("/api/tasks/1").json()
    assert body["kind"] == "test_ai_key" and body["status"] == "succeeded" and body["result"] == {"ok": True}
    assert client.get("/api/tasks/99").status_code == 404


async def read_sse(app, headers=None, want=2):
    """Drive the ASGI app by hand: collect `want` body chunks, then send http.disconnect."""
    chunks, disconnect, head = [], asyncio.Event(), {}
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "path": "/api/events",
             "raw_path": b"/api/events", "query_string": b"", "scheme": "http", "server": ("127.0.0.1", 8765),
             "client": ("127.0.0.1", 1), "root_path": "", "app": app,
             "headers": [(b"host", b"127.0.0.1:8765"), (b"x-access-token", TEST_TOKEN.encode()), *[(k.encode(), v.encode()) for k, v in (headers or {}).items()]]}
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await disconnect.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.start":
            head["status"], head["headers"] = message["status"], dict(message["headers"])
        elif message["type"] == "http.response.body" and message.get("body"):
            chunks.append(message["body"].decode())
            if len(chunks) >= want:
                disconnect.set()

    await asyncio.wait_for(app(scope, receive, send), 10)
    return head, chunks


def make_app(engine):
    app = create_app()
    app.dependency_overrides[get_engine] = lambda: engine
    app.dependency_overrides[get_clock] = lambda: FakeClock(NOW)
    app.state.access_token = TEST_TOKEN
    return app


def test_sse_contract_headers_and_frames_validate_against_ssefame(engine):
    sink = DbEventSink(engine, lambda: NOW)
    sink.emit(SseRunStarted(type="run_started", run_id=1, trigger="manual"))
    sink.emit(SseRunFinished(type="run_finished", run_id=1, status="succeeded"))
    head, chunks = asyncio.run(read_sse(make_app(engine), {"last-event-id": "0"}, want=2))
    assert head["status"] == 200 and head["headers"][b"content-type"].startswith(b"text/event-stream")
    assert head["headers"][b"cache-control"] == b"no-store"
    frames = [SseFrame.model_validate(json.loads(c.split("data: ", 1)[1])) for c in chunks]
    assert [f.event.type for f in frames] == ["run_started", "run_finished"]
    assert chunks[0].startswith(f"id: {frames[0].id}\nevent: run_started\n")


def test_sse_resumes_after_last_event_id_and_fresh_connections_skip_history(engine):
    sink = DbEventSink(engine, lambda: NOW)
    sink.emit(SseRunStarted(type="run_started", run_id=1, trigger="manual"))
    sink.emit(SseRunFinished(type="run_finished", run_id=1, status="succeeded"))
    _, resumed = asyncio.run(read_sse(make_app(engine), {"last-event-id": "1"}, want=1))
    assert "run_finished" in resumed[0]

    async def fresh():
        app = make_app(engine)
        task = asyncio.create_task(read_sse(app, want=1))
        await asyncio.sleep(0.3)
        sink.emit(SseRunStarted(type="run_started", run_id=2, trigger="schedule"))
        return await task

    _, live = asyncio.run(fresh())
    assert '"run_id":2' in live[0].replace(" ", "")


def test_no_secrets_in_events(engine, clock, tmp_path):
    """A run whose step errors carry key material still streams only typed ids and enums."""
    from tests.pipeline.harness import make_harness
    from contracts.ports import LLMError

    h = make_harness(engine, clock, tmp_path)
    h.jobs.add_job("J-0001")
    h.scorer.llm_error = LLMError("invalid_key", "sk-ant-api03-CANARYCANARYCANARY Bearer abcdefghijklmnopqrstuvwx")
    h.execute(h.new_run())
    from jhp.pipeline.events import EventReader

    blob = " ".join(f.model_dump_json() for f in EventReader(engine).read_after(0))
    assert "CANARY" not in blob and "sk-ant" not in blob and "Bearer" not in blob and blob


def test_unsafe_last_event_id_is_ignored(engine):
    from starlette.requests import Request

    from jhp.api.routers.events import _last_event_id
    from jhp.pipeline.events import EventReader

    request = Request({"type": "http", "headers": [(b"last-event-id", b"1; DROP TABLE x")]})
    assert _last_event_id(request, EventReader(engine)) == 0


@pytest.mark.parametrize("damage", [
    {"payload": "{not json"}, {"payload": "[1]"}, {"result": "{not json"}, {"result": '"text"'}, {"kind": "no_such_kind"},
    {"status": "exploded"}, {"created_at": "yesterday"}, {"payload": "[" * 100_000}])
def test_a_damaged_task_row_is_a_clean_422_that_echoes_nothing(client, engine, damage):
    row = {"kind": "test_ai_key", "payload": "{}", "status": "succeeded", "created_at": "2026-12-09T06:00:00Z", **damage}
    with engine.begin() as conn:  # the CHECKs stop normal writes; a damaged file or an older version is not bound by them
        conn.exec_driver_sql("PRAGMA ignore_check_constraints=ON")
        conn.execute(insert(tables.tasks).values(**row))
        conn.exec_driver_sql("PRAGMA ignore_check_constraints=OFF")
    response = client.get("/api/tasks/1")
    assert response.status_code == 422 and "damaged" in response.json()["detail"]
    assert next(iter(damage.values()))[:12] not in response.text


@pytest.mark.parametrize("task_id", [2**63, 2**70, -(2**70), 0, -1])
def test_a_task_id_no_row_can_have_is_a_404(client, task_id):
    assert client.get(f"/api/tasks/{task_id}").status_code == 404
