import json
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from contracts import tables
from contracts.models import MAX_NDJSON_LINE_BYTES, ScannerJobLine, ScannerNetLine, ScanRequest, ScanSource, SourceResultLine, SummaryLine
from jhp.pipeline.scan_stage import ScannerScanStage
from jhp.pipeline.scanner_http import HttpScannerClient, ScannerError, split_lines, validate_base_url
from tests.pipeline.fakes import InboxSink

FIXTURE = Path(__file__).resolve().parents[2] / "contracts" / "fixtures" / "scanner_stream.ndjson"
TOKEN = "a" * 64


@pytest.fixture
def token_file(tmp_path):
    path = tmp_path / "scanner.token"
    path.write_text(TOKEN, encoding="ascii")
    return path


def request():
    return ScanRequest(scan_id=uuid4(), sources=[ScanSource(source_id=7, provider="greenhouse", entry={"board": "b"})])


def client_for(handler, token_file):
    return HttpScannerClient("http://scanner:8080", token_file, transport=httpx.MockTransport(handler))


def stream_handler(body: bytes, status=200, seen=None):
    def handler(req: httpx.Request):
        if seen is not None:
            seen.append(req)
        return httpx.Response(status, content=body, headers={"content-type": "application/x-ndjson"})
    return handler


def test_scan_sends_token_header_and_parses_the_fixture_stream(token_file):
    seen = []
    client = client_for(stream_handler(FIXTURE.read_bytes(), seen=seen), token_file)
    lines = list(client.scan(request()))
    assert seen[0].headers["X-Scanner-Token"] == TOKEN and seen[0].url.path == "/v1/scan"
    assert any(isinstance(x, ScannerJobLine) for x in lines)
    assert any(isinstance(x, SourceResultLine) for x in lines)
    assert any(isinstance(x, SummaryLine) for x in lines)
    assert any(isinstance(x, ScannerNetLine) for x in lines)


def test_malformed_and_unknown_lines_are_skipped_and_counted(token_file):
    good = FIXTURE.read_text(encoding="utf-8").splitlines()[0].encode()
    body = b"not json\n" + good + b"\n" + json.dumps({"type": "mystery"}).encode() + b"\n\n"
    client = client_for(stream_handler(body), token_file)
    assert len(list(client.scan(request()))) == 1 and client.skipped_lines == 2


def test_oversized_line_is_discarded_without_buffering_it_all():
    big = b"x" * (MAX_NDJSON_LINE_BYTES + 10)
    chunks = iter([b"ok1\n", big[:700_000], big[700_000:], b"\nok2\n"])
    assert list(split_lines(chunks)) == [(b"ok1", True), (None, False), (b"ok2", True)]


def test_lines_split_across_chunks_are_reassembled_and_last_line_needs_no_newline():
    assert list(split_lines(iter([b"a", b"b\nc", b"d"]))) == [(b"ab", True), (b"cd", True)]


def test_non_200_raises_scanner_error_without_leaking_the_token(token_file):
    client = client_for(stream_handler(b"denied " + TOKEN.encode(), status=401), token_file)
    with pytest.raises(ScannerError) as info:
        list(client.scan(request()))
    assert TOKEN not in str(info.value) and "401" in str(info.value)


def test_connection_failure_becomes_scanner_error(token_file):
    def boom(req):
        raise httpx.ConnectError("refused")

    with pytest.raises(ScannerError):
        list(client_for(boom, token_file).scan(request()))


def test_missing_or_empty_token_file_fails_closed(tmp_path):
    client = HttpScannerClient("http://scanner:8080", tmp_path / "nope", transport=httpx.MockTransport(stream_handler(b"")))
    with pytest.raises(ScannerError):
        list(client.scan(request()))
    empty = tmp_path / "empty"
    empty.write_text("  ", encoding="ascii")
    with pytest.raises(ScannerError):
        HttpScannerClient("http://scanner:8080", empty, transport=httpx.MockTransport(stream_handler(b""))).fetch_posting(
            "https://jobs.example.com/1")


@pytest.mark.parametrize("url", ["ftp://scanner", "http://user:pw@scanner:8080", "scanner:8080", "http://"])
def test_base_url_validation(url):
    with pytest.raises(ValueError):
        validate_base_url(url)


def test_fetch_and_liveness_round_trip(token_file):
    from contracts.models import LivenessQuery

    fetch_body = json.dumps({
        "job": {"title": "ML Engineer", "url": "https://jobs.example.com/1", "company": "Acme Example Ltd",
                "descriptionText": "text", "trust": {"score": 0.9, "flags": []}},
        "fetch_meta": {"final_url": "https://jobs.example.com/1", "robots": "allowed", "jsonld": False, "hosts": []}})
    live_body = json.dumps({"items": [{"url": "https://jobs.example.com/1", "state": "live", "reason_code": "ok"}],
                            "hosts": []})

    def handler(req):
        return httpx.Response(200, content=fetch_body if req.url.path == "/v1/fetch-posting" else live_body)

    client = client_for(handler, token_file)
    assert client.fetch_posting("https://jobs.example.com/1").job.title == "ML Engineer"
    assert client.liveness([LivenessQuery(url="https://jobs.example.com/1")])[0].state == "live"


def test_scanner_fixture_stream_to_inbox_through_the_scan_stage(engine, clock, token_file):
    recorded = []

    class NetLog:
        def record(self, component, host, purpose, status, size):
            recorded.append((component, host, purpose))

    client = client_for(stream_handler(FIXTURE.read_bytes()), token_file)
    sink = InboxSink(engine, clock)
    stage = ScannerScanStage(client, lambda: [ScanSource(source_id=7, provider="greenhouse", entry={}),
                                              ScanSource(source_id=9, provider="lever", entry={})], sink, NetLog())
    summary = stage.run(1)
    assert summary.postings == 5 and sink.count == 5
    assert recorded and all(c == "scanner" and p == "job_source" for c, _, p in recorded)
    from sqlalchemy import select

    with engine.connect() as conn:
        rows = conn.execute(select(tables.inbox)).all()
    assert len(rows) == 5 and all(r.origin == "scanner" for r in rows)


def test_scan_stage_with_no_sources_does_nothing(clock, engine):
    stage = ScannerScanStage(object(), lambda: [], InboxSink(engine, clock))
    assert stage.run(1).notes == ("scan: no enabled sources",)
