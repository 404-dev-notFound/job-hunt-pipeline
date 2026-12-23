"""Cross-language conformance: the Node scanner's NDJSON is parsed by the contract's pydantic models."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from contracts.models import (
    MAX_NDJSON_LINE_BYTES,
    ScannerJobLine,
    ScannerNetLine,
    SourceResultLine,
    SummaryLine,
    parse_scanner_line,
)

SCANNER = Path(__file__).resolve().parents[3] / "scanner"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_every_line_the_scanner_emits_parses_under_the_contract_models() -> None:
    out = subprocess.run([NODE, "tools/emit-stream.mjs"], cwd=SCANNER, capture_output=True, check=True, timeout=60).stdout
    raw_lines = out.split(b"\n")
    assert raw_lines[-1] == b"", "the stream ends with a newline"
    parsed = []
    for raw in raw_lines[:-1]:
        assert len(raw) + 1 <= MAX_NDJSON_LINE_BYTES, "no line exceeds the cap (UTF-8 bytes, newline included)"
        parsed.append(parse_scanner_line(raw))
    kinds = [type(p) for p in parsed]
    assert kinds.count(ScannerJobLine) == 3
    assert kinds.count(ScannerNetLine) == 1
    assert kinds.count(SourceResultLine) == 3
    assert kinds[-1] is SummaryLine
    summary = parsed[-1]
    assert {f.source_id: f.status for f in summary.sources_failed} == {9: "rate_limited", 11: "blocked"}
    yc = next(p for p in parsed if isinstance(p, ScannerJobLine) and p.job.company == "Example Labs")
    assert sorted(yc.job.remoteScope or []) == ["CA", "US"]
    big = next(p for p in parsed if isinstance(p, ScannerJobLine) and p.job.company == "Acme Example Ltd" and p.job.listingIdentity)
    assert len(big.job.descriptionText) <= 12000 and big.job.descriptionHtmlRaw and "script" not in big.job.descriptionHtmlRaw
    # Python's str.splitlines() must not see a line break inside any record.
    assert all(len(line.decode("utf-8").splitlines()) == 1 for line in raw_lines[:-1])
    assert json.loads(raw_lines[0])["type"] in {"net", "job"}
