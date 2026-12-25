import copy
import json
from pathlib import Path

import pytest
from datetime import date, datetime, timezone

from contracts.ports import LLMRequest, LLMResult
from contracts.tables import create_test_engine
from jhp.domain.ingest import SqlIngestService
from jhp.scoring.factsheet import build_fact_sheet
from jhp.scoring.service import SqlScorer

from tests.description_texts import long_enough
from tests.domain.fakes import FakeJobsRepo
from contracts import tables
from contracts.models import Evaluation, NormalizedPosting, Profile

FIXTURES = Path(__file__).resolve().parents[2] / "contracts" / "fixtures"

POSTING_TEXT = (
    "Build and ship ranking models. Python, PyTorch, SQL. 3+ years of experience. "
    "Office in Dubai, hybrid. Salary AED 25,000 - 32,000 per month."
)


def _fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


QUOTE = "Python, PyTorch, SQL"  # occurs in POSTING_TEXT and in the default ingested posting


FACTS = [
    {"id": 2, "kind": "experience", "status": "confirmed", "data": {"title": "ML Engineer", "employer": "Example Analytics", "start": "2022-12", "end": "2026-11"}},
    {"id": 3, "kind": "skill", "status": "confirmed", "data": {"name": "Python, PyTorch and SQL in production"}},
    {"id": 9, "kind": "education", "status": "confirmed", "data": {"degree": "BSc Computer Science", "institution": "Example University", "end": "2022"}},
]
SHEET = build_fact_sheet(FACTS, date(2026, 12, 10))
FACT_QUOTES = {"skills_match": "Python, PyTorch and SQL in production", "experience_level": "ML Engineer @ Example Analytics"}


def seed_facts(engine):
    """The user has confirmed FACTS."""
    with engine.begin() as conn:
        for f in FACTS:
            conn.execute(tables.fact_base.insert().values(id=f["id"], kind=f["kind"], status=f["status"], data=json.dumps(f["data"]),
                                                          provenance="user_typed"))


def evidenced(data, quote=QUOTE):
    """Give every dimension a quote that occurs in the posting, and the two about the candidate a quote of the fact
    sheet, as an honest model would."""
    for dim in data["dimensions"]:
        dim["evidence_level"] = "supported" if dim["evidence_level"] == "unknown" else dim["evidence_level"]
        dim["evidence"] = [{"quote": quote, "source": "jd"}]
        if dim["id"] in FACT_QUOTES:
            dim["evidence"].append({"quote": FACT_QUOTES[dim["id"]], "source": "profile"})
    return data


@pytest.fixture
def make_eval():
    """An Evaluation built from the contract fixture; `patch` is applied as nested overrides (dicts merge)."""
    base = _fixture("evaluation.json")

    def merge(dst, src):
        for key, value in src.items():
            if isinstance(value, dict) and isinstance(dst.get(key), dict):
                merge(dst[key], value)
            else:
                dst[key] = value

    def _make(bare=False, **patch):
        data = copy.deepcopy(base)
        merge(data, patch)
        if not bare:
            evidenced(data)
        return Evaluation.model_validate(data)

    return _make


@pytest.fixture
def make_profile():
    def _make(**fields):
        return Profile.model_validate({"target_locations": ["Dubai"], "languages": ["English (C1)"], **fields})

    return _make


@pytest.fixture
def make_posting():
    base = _fixture("normalized_posting.json")

    def _make(**overrides):
        return NormalizedPosting.model_validate({**base, **overrides})

    return _make


# --------------------------------------------------------------------------- service fixtures (real SQLite, fakes for ports)



NOW = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)


class FixedClock:
    def now(self):
        return NOW


class FakeRouter:
    """Deterministic fake LLM: answers per output model, records every request, never touches a network."""

    def __init__(self):
        self.requests: list[LLMRequest] = []
        self.answers = {
            "contracts.models.TriageOutput": {
                "archetype_fit": 5, "comp_fit": 4, "location_fit": 5, "cv_match": 4, "soft_flags": [], "hard_dq": None,
                "reason": "Direct archetype hit.",
            },
            "contracts.models.Evaluation": evidenced(_fixture("evaluation.json")),
        }
        self.error = None

    async def complete(self, req: LLMRequest) -> LLMResult:
        self.requests.append(req)
        if self.error:
            raise self.error
        answer = self.answers[req.output_model]
        parsed = answer(req) if callable(answer) else answer
        return LLMResult(parsed=parsed, model="fake-model", tokens_in=1000, tokens_out=200, tokens_cached=0, est_cost_usd=0.0)


@pytest.fixture
def engine(tmp_path):
    eng = create_test_engine(tmp_path / "app.sqlite")
    seed_facts(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def profile():
    return Profile(target_titles=["machine learning engineer", "ai engineer"], target_locations=["Dubai"], languages=["English (C1)"],
                   headline="ML engineer", summary="Ships ranking models.")


@pytest.fixture
def repo(engine):
    return FakeJobsRepo(engine)


@pytest.fixture
def router():
    return FakeRouter()


@pytest.fixture
def scorer(engine, router, repo, profile):
    return SqlScorer(engine, router, repo, lambda: profile, FixedClock())


@pytest.fixture
def ingest_job(engine, repo, profile, make_posting):
    service = SqlIngestService(engine, repo, lambda: profile, FixedClock())
    counter = {"n": 0}

    def _ingest(**overrides):
        counter["n"] += 1
        overrides["description_text"] = long_enough(overrides.get("description_text", make_posting().description_text))
        fields = {"url": f"https://jobs.example.com/{counter['n']}", "apply_url": None, "listing_identity": None,
                  "company": f"Company {counter['n']}", **overrides}
        result = service.ingest(make_posting(**fields))
        assert result.job_id, result
        return result.job_id

    return _ingest


@pytest.fixture
def set_status_job(engine):
    from sqlalchemy import update

    def _set(job_id, status):
        with engine.begin() as conn:
            conn.execute(update(tables.jobs).where(tables.jobs.c.job_id == job_id).values(status=status))

    return _set


@pytest.fixture
def anyio_backend():
    return "asyncio"
