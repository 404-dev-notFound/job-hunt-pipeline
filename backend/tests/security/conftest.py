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


@pytest.fixture
def scorer_inputs():
    """What the scorer does with stored text before a model call (guard + delimiter escape + header)."""
    from jhp.security.gate import escape_delimiters, guard_text_for_llm

    def prepare(text):
        guarded = guard_text_for_llm(text)
        return escape_delimiters("Company: x\nRole: y\n\n") + guarded.text

    return prepare
