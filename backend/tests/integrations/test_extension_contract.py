"""The extension's golden request bodies (extension/tests/golden) must satisfy the server's strict schemas."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from contracts.models import IngestEvent, IngestPosting, NormalizedPosting

GOLDEN = Path(__file__).resolve().parents[3] / "extension" / "tests" / "golden"
POSTINGS = sorted(p for p in GOLDEN.glob("*.json") if not p.name.startswith("event_"))
EVENTS = sorted(GOLDEN.glob("event_*.json"))


def test_goldens_exist():
    assert len(POSTINGS) >= 5 and EVENTS


@pytest.mark.parametrize("path", POSTINGS, ids=lambda p: p.stem)
def test_extension_posting_body_is_valid_ingest_posting(path):
    posting = IngestPosting.model_validate(json.loads(path.read_text(encoding="utf-8")))
    assert posting.capture.method == "extension_click"
    normalized = NormalizedPosting.from_ingest(posting)
    assert normalized.origin == "extension" and len(normalized.description_text) >= 200


@pytest.mark.parametrize("path", EVENTS, ids=lambda p: p.stem)
def test_extension_wall_event_is_valid(path):
    event = IngestEvent.model_validate(json.loads(path.read_text(encoding="utf-8")))
    assert event.wall in {"login", "captcha", "human_check", "blocked", "rate_limited", "extraction_failed"}
