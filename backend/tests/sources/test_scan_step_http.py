"""The scan step through the REAL HTTP client against the harness' fake scanner (node), a real database, real NDJSON."""
import json
import os
import shutil
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest
from sqlalchemy import func, insert, select

from contracts import tables
from contracts.models import ScanRequest
from jhp.sources.scan_step import SourceScanStage
from jhp.sources.scanner_client import HttpScannerClient, ScannerError
from jhp.sources.sinks import InboxSink, NetworkLogSink
from jhp.sources.store import SourcesStore

ROOT = Path(__file__).resolve().parents[3]
FAKE = ROOT / "tests" / "e2e" / "fakes" / "fake_scanner.mjs"
FIXTURES = ROOT / "backend" / "contracts" / "fixtures"
TOKEN = "c" * 64
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def fake_scanner(tmp_path):
    token_file, port = tmp_path / "scanner.token", free_port()
    token_file.write_text(TOKEN, encoding="ascii")
    env = {**os.environ, "JHP_SCANNER_TOKEN_FILE": str(token_file), "JHP_SCANNER_PORT": str(port), "JHP_FIXTURES_DIR": str(FIXTURES)}
    process = subprocess.Popen(["node", str(FAKE)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1).read()
                break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("the fake scanner did not start")
        yield f"http://127.0.0.1:{port}"
    finally:
        process.terminate()
        process.wait(timeout=10)


def test_a_scan_over_http_lands_the_posting_and_stamps_the_sources_health(engine, fake_scanner):
    with engine.begin() as conn:
        conn.execute(insert(tables.sources).values(
            id=7, scope="seed", seed_id="acme", name="Acme", kind="ats_api", provider="greenhouse", tier=1, enabled=1, fail_count=2,
            config=json.dumps({"entry": {"slug": "acme-example"}, "location_policy": "standard"})))
    client = HttpScannerClient(fake_scanner, TOKEN)
    try:
        summary = SourceScanStage(client, SourcesStore(engine), InboxSink(engine), NetworkLogSink(engine)).run(1)
    finally:
        client.close()
    assert (summary.postings, summary.sources_ok, summary.sources_failed, summary.skipped_lines) == (1, 1, 0, 0) and client.skipped_lines == 0
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(tables.inbox)).scalar() == 1
        source = conn.execute(select(tables.sources).where(tables.sources.c.id == 7)).one()
    assert (source.scrape_status, source.fail_count) == ("reachable", 0) and source.last_ok_at


def test_a_wrong_token_is_refused_and_never_echoed(engine, fake_scanner):
    client = HttpScannerClient(fake_scanner, "d" * 64)
    try:
        with pytest.raises(ScannerError) as refused:
            list(client.scan(ScanRequest(scan_id="4f9c2c6e-2d1b-4c7e-9a51-3f0f6f0c1a11", sources=[])))
    finally:
        client.close()
    assert "401" in str(refused.value) and "d" * 64 not in str(refused.value)
