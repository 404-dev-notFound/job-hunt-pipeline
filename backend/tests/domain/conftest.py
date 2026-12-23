import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from contracts import tables
from contracts.models import NormalizedPosting, Profile, inbox_payload_json
from contracts.tables import create_test_engine
from jhp.domain.ingest import SqlIngestService
from sqlalchemy import update

from tests.domain.fakes import FakeJobsRepo

FIXTURES = Path(__file__).resolve().parents[2] / "contracts" / "fixtures"
NOW = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)


class FixedClock:
    def __init__(self, now=NOW):
        self.current = now

    def now(self):
        return self.current


@pytest.fixture
def make_posting():
    base = json.loads((FIXTURES / "normalized_posting.json").read_text(encoding="utf-8"))

    def _make(**overrides):
        return NormalizedPosting.model_validate({**base, **overrides})

    return _make


@pytest.fixture
def engine(tmp_path):
    eng = create_test_engine(tmp_path / "app.sqlite")
    yield eng
    eng.dispose()


@pytest.fixture
def clock():
    return FixedClock()


@pytest.fixture
def profile():
    return Profile(target_titles=["machine learning engineer", "ai engineer"], target_locations=["Dubai"],
                   languages=["English (C1)"])


@pytest.fixture
def repo(engine):
    return FakeJobsRepo(engine)


@pytest.fixture
def service(engine, repo, profile, clock):
    return SqlIngestService(engine, repo, lambda: profile, clock)


@pytest.fixture
def add_inbox(engine):
    counter = {"n": 0}

    def _add(posting=None, payload=None, origin="scanner", source_id=None):
        counter["n"] += 1
        body = payload if payload is not None else inbox_payload_json(posting)
        with engine.begin() as conn:
            conn.execute(tables.inbox.insert().values(
                client_id=f"c-{counter['n']}", origin=origin, source_id=source_id, payload=body,
                received_at=NOW.isoformat()))
        return counter["n"]

    return _add


@pytest.fixture
def set_status(engine):
    def _set(job_id, status):
        with engine.begin() as conn:
            conn.execute(update(tables.jobs).where(tables.jobs.c.job_id == job_id).values(status=status))

    return _set
