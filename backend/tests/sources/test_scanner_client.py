"""Worker-side ScannerClient over httpx.MockTransport: no network."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from contracts.models import (
    LivenessQuery,
    ScannerJobLine,
    ScannerNetLine,
    ScanRequest,
    ScanSource,
    SourceResultLine,
    SummaryLine,
)
from jhp.sources.scanner_client import HttpScannerClient, ScannerError

TOKEN = "a" * 64
FIXTURES = Path(__file__).resolve().parents[2] / "contracts" / "fixtures"


def _client(handler: Any) -> HttpScannerClient:
    return HttpScannerClient("http://scanner:8080", TOKEN, transport=httpx.MockTransport(handler))


def _request() -> ScanRequest:
    return ScanRequest(scan_id="4f9c2c6e-2d1b-4c7e-9a51-3f0f6f0c1a11", sources=[ScanSource(source_id=7, provider="greenhouse", entry={"slug": "acme-example"})])


def _ndjson(lines: list[str]) -> httpx.Response:
    return httpx.Response(200, headers={"content-type": "application/x-ndjson"}, content=("\n".join(lines) + "\n").encode())


def test_scan_streams_the_contract_fixture_stream_and_sends_the_token() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["token"] = request.headers.get("x-scanner-token")
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return _ndjson((FIXTURES / "scanner_stream.ndjson").read_text(encoding="utf-8").splitlines())

    client = _client(handler)
    lines = list(client.scan(_request()))
    assert seen["token"] == TOKEN and seen["path"] == "/v1/scan"
    assert seen["body"]["sources"][0]["entry"] == {"slug": "acme-example"}
    kinds = [type(line) for line in lines]
    assert kinds.count(ScannerJobLine) == 5 and ScannerNetLine in kinds and SourceResultLine in kinds and kinds[-1] is SummaryLine
    assert client.skipped_lines == 0


def test_bad_lines_are_skipped_and_counted_never_fatal() -> None:
    good = (FIXTURES / "scanner_stream.ndjson").read_text(encoding="utf-8").splitlines()
    bad = ["{not json", '{"type": "job"}', '{"type": "mystery"}', "[]", json.dumps({"type": "summary", "sources_ok": -1, "sources_failed": [], "elapsed_s": 1})]
    client = _client(lambda _r: _ndjson([good[0], *bad, *good[1:]]))
    lines = list(client.scan(_request()))
    assert len(lines) == len(good)
    assert client.skipped_lines == len(bad)


def test_oversize_line_is_skipped() -> None:
    huge = json.dumps({"type": "net", "host": "a.example.com", "status": "200", "bytes": 1, "pad": "x" * (1024 * 1024)})
    ok = json.dumps({"type": "summary", "sources_ok": 0, "sources_failed": [], "elapsed_s": 0.1})
    client = _client(lambda _r: _ndjson([huge, ok]))
    assert [type(line) for line in client.scan(_request())] == [SummaryLine]
    assert client.skipped_lines == 1


def test_429_source_result_passes_through_untouched_for_the_caller_to_not_count() -> None:
    line = {"type": "source_result", "source_id": 9, "status": "rate_limited", "count": 0, "elapsed_ms": 10, "http_status": 429}
    got = list(_client(lambda _r: _ndjson([json.dumps(line)])).scan(_request()))
    assert isinstance(got[0], SourceResultLine) and got[0].status == "rate_limited"


def test_one_source_failure_is_not_fatal_to_the_stream() -> None:
    fail = {"type": "source_result", "source_id": 1, "status": "server", "count": 0, "elapsed_ms": 10, "http_status": 503}
    ok = {"type": "source_result", "source_id": 2, "status": "reachable", "count": 3, "elapsed_ms": 10, "http_status": 200}
    summary = {"type": "summary", "sources_ok": 1, "sources_failed": [{"source_id": 1, "status": "server"}], "elapsed_s": 0.2}
    got = list(_client(lambda _r: _ndjson([json.dumps(x) for x in (fail, ok, summary)])).scan(_request()))
    assert [type(x) for x in got] == [SourceResultLine, SourceResultLine, SummaryLine]


@pytest.mark.parametrize("status", [401, 422, 500, 503])
def test_http_errors_raise_a_scanner_error_without_leaking_the_token(status: int) -> None:
    client = _client(lambda _r: httpx.Response(status, json={"error": "nope", "detail": "x"}))
    with pytest.raises(ScannerError) as err:
        list(client.scan(_request()))
    assert TOKEN not in str(err.value) and str(status) in str(err.value)


def test_transport_failure_becomes_a_scanner_error() -> None:
    def boom(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(ScannerError):
        list(_client(boom).scan(_request()))


def test_fetch_posting_and_liveness_validate_against_the_contract() -> None:
    posting = json.loads((FIXTURES / "fetch_posting_response.json").read_text(encoding="utf-8"))
    liveness = json.loads((FIXTURES / "liveness_response.json").read_text(encoding="utf-8"))

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-scanner-token"] == TOKEN
        return httpx.Response(200, json=posting if request.url.path == "/v1/fetch-posting" else liveness)

    client = _client(handler)
    result = client.fetch_posting("https://jobs.example.com/acme/openings/1042")
    assert result.job.title and result.fetch_meta.robots in {"allowed", "disallowed", "unreadable"}
    items = client.liveness([LivenessQuery(url="https://jobs.example.com/acme/openings/1042")])
    assert items[0].state == "live"
    assert client.last_liveness_hosts and client.last_liveness_hosts[0].host == "jobs.example.com"


def test_garbage_response_is_a_scanner_error() -> None:
    client = _client(lambda _r: httpx.Response(200, json={"unexpected": True}))
    with pytest.raises(ScannerError):
        client.fetch_posting("https://jobs.example.com/x")


def test_from_env_reads_the_token_file_and_rejects_a_malformed_one(tmp_path: Path) -> None:
    token_file = tmp_path / "scanner.token"
    token_file.write_text(TOKEN + "\n", encoding="ascii")
    client = HttpScannerClient.from_env({"JHP_SCANNER_URL": "http://scanner:8080", "JHP_SCANNER_TOKEN_FILE": str(token_file)})
    assert client.base_url == "http://scanner:8080"
    token_file.write_text("short", encoding="ascii")
    with pytest.raises(ScannerError):
        HttpScannerClient.from_env({"JHP_SCANNER_TOKEN_FILE": str(token_file)})


def test_a_deeply_nested_line_is_skipped_not_fatal() -> None:
    ok = json.dumps({"type": "summary", "sources_ok": 0, "sources_failed": [], "elapsed_s": 0.1})
    client = _client(lambda _r: _ndjson(["[" * 50_000, '{"type":' * 50_000, ok]))
    assert [type(line) for line in client.scan(_request())] == [SummaryLine]
    assert client.skipped_lines == 2


def test_a_deeply_nested_answer_is_a_scanner_error() -> None:
    client = _client(lambda _r: httpx.Response(200, content=b"[" * 50_000))
    with pytest.raises(ScannerError):
        client.fetch_posting("https://jobs.example.com/acme/openings/1042")


def test_no_error_message_ever_contains_the_token(tmp_path) -> None:
    def leaky(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot send {dict(request.headers)}")

    errors = []
    for call in (lambda c: list(c.scan(_request())), lambda c: c.fetch_posting("https://jobs.example.com/1")):
        with pytest.raises(ScannerError) as err:
            call(_client(leaky))
        errors.append(str(err.value))
    malformed = "Z" * 63
    token_file = tmp_path / "scanner.token"
    token_file.write_text(malformed, encoding="ascii")
    with pytest.raises(ScannerError) as err:
        HttpScannerClient.from_env({"JHP_SCANNER_TOKEN_FILE": str(token_file)})
    assert malformed not in str(err.value) and all(TOKEN not in message for message in errors)
