"""Regression: nothing secret reaches stdout/stderr/log records when the real app, served by uvicorn, fails."""
import asyncio
import logging
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from sqlalchemy import text

from jhp import init_main
from jhp.api.app import create_app
from jhp.core.config import load_config
from jhp.db.engine import write_transaction

API_KEY = "sk-ant-api03-CANARYAPIKEYCANARYAPIKEY-zzzz"
CV_TEXT = "CANARY_CV_TEXT Jane Example led a team of 40 at Example Corp"
PLAIN = "plainsecret-value-without-prefix-12345"


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _probe_router(app):
    router = APIRouter()

    @router.get("/probe/provider-error")
    def provider_error():
        raise RuntimeError(f"invalid x-api-key {API_KEY} rejected, Authorization: Bearer {API_KEY}")

    @router.get("/probe/sql-error")
    def sql_error():
        with write_transaction(app.state.services.engine) as conn:
            conn.execute(text("INSERT INTO table_that_does_not_exist(body) VALUES (:body)"), {"body": CV_TEXT})

    @router.get("/probe/repr")
    def show_repr():
        raise RuntimeError(f"state {app.state.services!r} token {app.state.access_token}")

    @router.get("/probe/mid-stream")
    def mid_stream():
        def chunks():
            yield b"first"
            raise RuntimeError(f"stream failed {API_KEY}")
        return StreamingResponse(chunks())

    app.include_router(router)


@pytest.fixture
def live_server(tmp_path):
    """Returns start(): the server must be created inside the test so uvicorn's handlers bind to the live capture."""
    stops = []

    def start():
        port = _free_port()
        secrets_dir = tmp_path / "secrets"
        init_main.ensure_secrets(secrets_dir)
        (tmp_path / "ws").mkdir()
        config = load_config({"JHP_DATA_DIR": str(tmp_path / "data"), "JHP_SECRETS_DIR": str(secrets_dir),
                              "JHP_WORKSPACE_DIR": str(tmp_path / "ws"), "JHP_ENV": "test",
                              "JHP_PUBLIC_ORIGIN": f"http://127.0.0.1:{port}"})
        app = create_app(config)
        _probe_router(app)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="info"))
        thread = threading.Thread(target=lambda: asyncio.run(server.serve()), daemon=True)
        thread.start()
        deadline = time.time() + 20
        while not server.started and time.time() < deadline:
            time.sleep(0.05)
        assert server.started

        def stop():
            server.should_exit = True
            thread.join(timeout=10)

        stops.append(stop)
        return port, app, stop

    yield start
    for stop in stops:
        stop()


def test_unhandled_errors_never_leak_secrets_into_output_or_logs(live_server, capfd, caplog):
    port, app, stop = live_server()
    caplog.set_level(logging.DEBUG)
    app.state.services.secrets.put("apollo", PLAIN)
    token = app.state.access_token
    # the probe routes live outside /api, so they need no token; call them directly as well
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10) as client:
        for path in ("provider-error", "sql-error", "repr"):
            response = client.get(f"/probe/{path}")
            assert response.status_code == 500
            assert response.json() == {"detail": "internal error"}
            assert response.headers["x-content-type-options"] == "nosniff"
            assert "default-src 'self'" in response.headers["content-security-policy"]
        try:
            client.get("/probe/mid-stream")
        except httpx.HTTPError:
            pass  # the connection is cut after the first chunk; the server must still log redacted
    time.sleep(0.3)
    stop()  # no log line may be written to a closed capture stream afterwards
    out, err = capfd.readouterr()
    everything = out + err + caplog.text
    assert "Traceback" in everything or "unhandled error" in everything  # the failures were logged at all
    for canary in ("CANARYAPIKEY", "CANARY_CV_TEXT", token, "jhp_at_"):
        assert canary not in everything, (canary, everything[max(0, everything.find(canary) - 600): everything.find(canary) + 200])
