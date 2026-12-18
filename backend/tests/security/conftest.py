import json
from pathlib import Path

import pytest
from contracts.models import NormalizedPosting

FIXTURES = Path(__file__).resolve().parents[2] / "contracts" / "fixtures"


@pytest.fixture
def make_posting():
    """A valid NormalizedPosting (contract fixture) with fields overridden."""
    base = json.loads((FIXTURES / "normalized_posting.json").read_text(encoding="utf-8"))

    def _make(**overrides):
        return NormalizedPosting.model_validate({**base, **overrides})

    return _make
