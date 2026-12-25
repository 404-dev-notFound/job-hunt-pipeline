"""Every request carries its prompt's own timeout (jhp.llm.prompts.SPECS), not the 60 s default of LLMRequest:
a slow honest answer (evaluate asks for thousands of tokens, non-streaming) must not be cut off and then paid for again."""
import ast
from pathlib import Path

import pytest

import jhp

from contracts.models import Tier
from jhp.cv import prompts as cv_prompts
from jhp.cv.slots import SlotMap
from jhp.llm.prompts import SPECS, PromptLibrary
from jhp.wiring import LibraryPrompts


def test_the_scorers_prompt_specs_carry_the_library_timeouts():
    prompts = LibraryPrompts(PromptLibrary())
    assert prompts.evaluate().timeout_s == SPECS["evaluate"].timeout_s == 120
    assert prompts.triage().timeout_s == SPECS["triage"].timeout_s


@pytest.mark.parametrize("name", ["parse_cv", "tailor", "answers", "outreach", "cover"])
def test_the_cv_and_drafts_requests_carry_the_library_timeouts(name):
    assert cv_prompts.request(name, "system", [], "text", Tier.SCORE, 100).timeout_s == SPECS[name].timeout_s


def test_the_tailor_request_has_the_longest_timeout():
    request = cv_prompts.tailor_request("facts", SlotMap(tex="", summary=None, entries=[], skills=[]), "Acme", "ML", "posting")
    assert request.timeout_s == 180


def test_every_request_in_the_code_base_names_its_timeout():
    """LLMRequest has a 60 s default, so a request built without one is silently cut short."""
    calls = [(path.name, node) for path in Path(jhp.__file__).parent.rglob("*.py")
             for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "LLMRequest"]
    assert len(calls) >= 4
    assert [name for name, node in calls if "timeout_s" not in {k.arg for k in node.keywords}] == []


def test_a_prompt_source_cannot_leave_the_timeout_out():
    from jhp.scoring.service import PromptSpec, StaticPrompts
    with pytest.raises(TypeError):
        PromptSpec("evaluate", "v1", "system", 100)
    assert (StaticPrompts().triage().timeout_s, StaticPrompts().evaluate().timeout_s) == (60, 120)
