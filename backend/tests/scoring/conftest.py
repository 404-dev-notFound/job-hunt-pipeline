import copy
import json
from pathlib import Path

import pytest
from contracts.models import Evaluation, NormalizedPosting, Profile

FIXTURES = Path(__file__).resolve().parents[2] / "contracts" / "fixtures"

POSTING_TEXT = (
    "Build and ship ranking models. Python, PyTorch, SQL. 3+ years of experience. "
    "Office in Dubai, hybrid. Salary AED 25,000 - 32,000 per month."
)


def _fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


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

    def _make(**patch):
        data = copy.deepcopy(base)
        merge(data, patch)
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
