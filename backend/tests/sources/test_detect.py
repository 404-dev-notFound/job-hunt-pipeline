"""detect_source: ATS detection from a user-pasted careers URL (offline), verification through the scanner (fake)."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from typing import Any

import pytest
from contracts.models import LivenessQuery, ScanRequest, parse_scanner_line
from jhp.sources.detect import Detection, detect_from_url, run_detect_source
from jhp.worker.handlers.sources import HANDLERS

from contracts.models import TaskKind


@pytest.mark.parametrize(
    ("url", "provider", "entry"),
    [
        ("https://job-boards.greenhouse.io/acme-example", "greenhouse", {"slug": "acme-example"}),
        ("https://boards.greenhouse.io/acme-example/jobs/123", "greenhouse", {"slug": "acme-example"}),
        ("https://boards.eu.greenhouse.io/acme-example", "greenhouse", {"slug": "acme-example"}),
        ("https://jobs.lever.co/acme-example/abc-123", "lever", {"slug": "acme-example"}),
        ("https://jobs.eu.lever.co/acme-example", "lever", {"slug": "acme-example"}),
        ("https://jobs.ashbyhq.com/acme-example", "ashby", {"slug": "acme-example"}),
        ("https://apply.workable.com/acme-example/", "workable", {"slug": "acme-example"}),
        ("https://jobs.smartrecruiters.com/AcmeExample", "smartrecruiters", {"slug": "AcmeExample"}),
        ("https://acme-example.recruitee.com/", "recruitee", {"slug": "acme-example"}),
        ("https://acme-example.teamtailor.com/jobs", "teamtailor", {"slug": "acme-example"}),
        ("https://acme-example.pinpointhq.com", "pinpoint", {"slug": "acme-example"}),
    ],
)
def test_slug_ats_urls(url: str, provider: str, entry: dict[str, str]) -> None:
    found = detect_from_url(url)
    assert found is not None
    assert found.provider == provider
    assert found.entry == entry
    assert found.kind == "ats_api"
    assert found.name


def test_workday_oracle_successfactors_use_the_careers_url() -> None:
    wd = detect_from_url("https://acme.wd3.myworkdayjobs.com/en-US/External/job/Dubai/x_R-1")
    assert wd == Detection("workday", "ats_api", {"careers_url": "https://acme.wd3.myworkdayjobs.com/en-US/External"}, "Acme")
    orc = detect_from_url("https://acme.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/jobs")
    assert orc and orc.provider == "oraclecloud"
    assert orc.entry["careers_url"] == "https://acme.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1"
    sf = detect_from_url("https://careers.acme.successfactors.eu/search/")
    assert sf and sf.provider == "successfactors"


@pytest.mark.parametrize(
    "url",
    [
        "http://jobs.lever.co/acme",  # not https
        "https://jobs.lever.co.evil.example/acme",  # suffix spoof
        "https://evil.example/jobs.lever.co/acme",  # path spoof
        "https://user:pw@jobs.lever.co/acme",  # credentials
        "https://jobs.lever.co/",  # no slug
        "https://jobs.lever.co/../etc",  # bad slug
        "https://jobs.lever.co:8443/acme",  # port
        "https://127.0.0.1/acme",
        "https://localhost/jobs",
        "https://careers.example.net/",  # unknown ATS
        "not a url",
        "",
    ],
)
def test_not_detected(url: str) -> None:
    assert detect_from_url(url) is None


class FakeScanner:
    def __init__(self, lines: list[dict[str, Any]] | Exception) -> None:
        self.lines = lines
        self.requests: list[ScanRequest] = []

    def scan(self, req: ScanRequest) -> Iterator[Any]:
        self.requests.append(req)
        if isinstance(self.lines, Exception):
            raise self.lines
        for line in self.lines:
            yield parse_scanner_line(json.dumps(line))

    def fetch_posting(self, url: str) -> Any:  # pragma: no cover - protocol filler
        raise NotImplementedError

    def liveness(self, items: list[LivenessQuery]) -> list[Any]:  # pragma: no cover - protocol filler
        raise NotImplementedError


def _job(title: str) -> dict[str, Any]:
    return {"type": "job", "source_id": 0, "job": {"title": title, "url": "https://jobs.example.com/1", "company": "Acme", "descriptionText": "x", "trust": {"score": 0.9, "flags": []}}}


def test_run_detect_source_verifies_through_the_scanner() -> None:
    scanner = FakeScanner([_job("ML Engineer"), {"type": "source_result", "source_id": 0, "status": "reachable", "count": 1, "elapsed_ms": 5, "http_status": 200},
                           {"type": "summary", "sources_ok": 1, "sources_failed": [], "elapsed_s": 0.1}])
    result = run_detect_source({"url": "https://jobs.lever.co/acme-example", "name": None}, scanner)
    assert result["detected"] is True
    assert result["provider"] == "lever"
    assert result["entry"] == {"slug": "acme-example", "name": "Acme Example"}
    assert result["location_policy"] == "standard"
    assert result["verification"] == {"status": "reachable", "count": 1, "http_status": 200, "sample_titles": ["ML Engineer"]}
    request = scanner.requests[0]
    assert request.sources[0].provider == "lever" and request.sources[0].max_pages == 1


def test_user_supplied_name_wins_and_is_trimmed() -> None:
    scanner = FakeScanner([{"type": "source_result", "source_id": 0, "status": "empty", "count": 0, "elapsed_ms": 5}])
    result = run_detect_source({"url": "https://jobs.lever.co/acme-example", "name": "  My Pick  "}, scanner)
    assert result["entry"]["name"] == "My Pick"
    assert result["verification"]["status"] == "empty"


def test_unrecognised_url_is_a_clean_negative_result_and_never_scans() -> None:
    scanner = FakeScanner([])
    result = run_detect_source({"url": "https://careers.example.net/"}, scanner)
    assert result == {"detected": False, "reason": "unrecognized_careers_url"}
    assert scanner.requests == []


def test_scanner_failure_keeps_the_detection_but_is_not_verified() -> None:
    result = run_detect_source({"url": "https://jobs.lever.co/acme-example"}, FakeScanner(RuntimeError("down")))
    assert result["detected"] is True
    assert result["verification"] == {"status": "network", "count": 0, "http_status": None, "sample_titles": []}


def test_slug_gone_is_reported_so_the_ui_can_warn() -> None:
    scanner = FakeScanner([{"type": "source_result", "source_id": 0, "status": "slug_gone", "count": 0, "elapsed_ms": 5, "http_status": 404}])
    assert run_detect_source({"url": "https://jobs.lever.co/acme-example"}, scanner)["verification"]["status"] == "slug_gone"


def test_sample_titles_are_bounded_plain_text() -> None:
    lines = [_job(f"T{n} " + "x" * 250) for n in range(8)]
    lines.append({"type": "source_result", "source_id": 0, "status": "reachable", "count": 8, "elapsed_ms": 5})
    verification = run_detect_source({"url": "https://jobs.lever.co/acme-example"}, FakeScanner(lines))["verification"]
    assert len(verification["sample_titles"]) == 3
    assert all(len(t) <= 120 for t in verification["sample_titles"])


@pytest.mark.parametrize("payload", [{}, {"url": "http://jobs.lever.co/acme"}, {"url": "https://x.example.com/", "extra": 1}, {"url": 5}])
def test_bad_payload_is_rejected(payload: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        run_detect_source(payload, FakeScanner([]))


def test_handler_is_registered_with_the_worker_registry_and_takes_ctx_and_payload() -> None:
    from jhp.worker.registry import TaskContext, invoke, load_handlers

    registry = load_handlers()
    assert not [e for e in registry.errors if "sources" in e or "detect_source" in e]
    handler = registry.get("detect_source")
    assert handler is HANDLERS[TaskKind.DETECT_SOURCE]
    scanner = FakeScanner([{"type": "source_result", "source_id": 0, "status": "reachable", "count": 0, "elapsed_ms": 1}])

    class Services:
        pass

    services = Services()
    services.scanner = scanner
    ctx = TaskContext(task_id=1, kind="detect_source", engine=None, clock=lambda: None, services=services)
    out = asyncio.run(invoke(handler, ctx, {"url": "https://jobs.ashbyhq.com/acme-example"}))
    assert out["provider"] == "ashby" and out["detected"] is True


def test_scanner_resolution_order_and_the_env_client_is_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    from jhp.worker import handlers
    from jhp.worker.handlers import sources as handler_module

    class Ctx:
        def __init__(self, services: Any) -> None:
            self.services = services

    direct, via_scan = object(), object()
    assert handler_module._wired_scanner(Ctx({"scanner": direct})) is direct

    class WithScan:
        scan = type("S", (), {"scanner": via_scan})()

    assert handler_module._wired_scanner(Ctx(WithScan())) is via_scan
    assert handler_module._wired_scanner(Ctx(None)) is None
    assert handlers is not None

    class EnvClient(FakeScanner):
        closed = False

        def close(self) -> None:
            EnvClient.closed = True

    created = EnvClient([{"type": "source_result", "source_id": 0, "status": "reachable", "count": 0, "elapsed_ms": 1}])
    monkeypatch.setattr(handler_module.HttpScannerClient, "from_env", staticmethod(lambda: created))
    out = handler_module.handle_detect_source(Ctx(None), {"url": "https://jobs.lever.co/acme-example"})
    assert out["provider"] == "lever" and EnvClient.closed is True
    EnvClient.closed = False
    with pytest.raises(ValueError):
        handler_module.handle_detect_source(Ctx(None), {"url": "http://bad"})
    assert EnvClient.closed is True, "closed even when the task fails"
