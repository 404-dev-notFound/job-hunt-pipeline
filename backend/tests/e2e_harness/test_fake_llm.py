"""The end-to-end harness' scripted model produces replies that pass the real validation path, grounded in the request."""
import asyncio
import importlib.util
import sys
from pathlib import Path

import pytest

from contracts.models import Tier
from contracts.ports import resolve_output_model
from jhp.llm.prompts import PromptLibrary

HARNESS = Path(__file__).resolve().parents[3] / "tests" / "e2e" / "fakes"
POSTING = ("Machine Learning Engineer\nAcme Example Ltd, Dubai (hybrid)\n\nBuild and ship ranking models for the marketplace.\n"
           "Python, PyTorch and SQL are required, plus 3+ years of production experience.")
CV = ("Jane Doe, AI Engineer, Dubai\nBuilt and served ranking models in Python and PyTorch for a marketplace.\n"
      "Reduced inference latency by batching requests across three services.")
FACTS = "[7] Built and served ranking models in Python and PyTorch for a marketplace.\n[9] Reduced inference latency by batching."
MODELS = {tier: "claude-haiku-5-5" for tier in Tier}


@pytest.fixture(scope="module")
def fake_llm():
    sys.path.insert(0, str(HARNESS))
    spec = importlib.util.spec_from_file_location("fake_llm", HARNESS / "fake_llm.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def request(name, untrusted="", context=None):
    return PromptLibrary().build_request(name, untrusted_text=untrusted, context=context or {})


class Done:
    def __init__(self, parsed):
        self.parsed = parsed


def complete(fake_llm, req):
    """Through the real provider path (schema check, repair), then into the contract model."""
    result = asyncio.run(fake_llm.ScriptedProvider(models=MODELS).complete(req))
    return Done(resolve_output_model(req.output_model).model_validate(result.parsed))


def test_triage_and_template_replies_validate(fake_llm):
    assert complete(fake_llm, request("triage", POSTING, {"profile_summary": "ML roles in Dubai"})).parsed.archetype_fit >= 1
    assert complete(fake_llm, request("propose_template", "I want supply chain roles")).parsed.target_titles


def test_evaluate_quotes_are_verbatim_lines_of_the_posting(fake_llm):
    result = complete(fake_llm, request("evaluate", POSTING, {"profile_summary": "ML roles", "rubric_version": "rubric-v1"}))
    quotes = [e.quote for d in result.parsed.dimensions for e in d.evidence]
    assert quotes and all(q in POSTING for q in quotes)
    assert all(r.jd_quote in POSTING for r in result.parsed.requirements)


def test_parse_cv_facts_quote_the_cv_verbatim(fake_llm):
    result = complete(fake_llm, request("parse_cv", CV))
    assert result.parsed.facts and all(f.source_quote in CV for f in result.parsed.facts)


def test_tailor_is_the_identity_edit(fake_llm):
    parsed = complete(fake_llm, request("tailor", POSTING, {"facts_block": FACTS, "slots_block": "summary-0: x"})).parsed
    assert parsed.summary is None and parsed.entries == [] and parsed.skills == []


@pytest.mark.parametrize("name", ["answers", "outreach", "cover"])
def test_drafts_cite_a_confirmed_fact_and_reuse_its_words(fake_llm, name):
    parsed = complete(fake_llm, request(name, POSTING, {"facts_block": FACTS})).parsed
    assert 7 in (parsed.fact_ids if hasattr(parsed, "fact_ids") else parsed.answers[0].fact_ids)
