"""The end-to-end harness' scripted model produces replies that pass the real validation path, grounded in the request."""
import asyncio
import importlib.util
import sys
from pathlib import Path

import pytest

from contracts.models import FactCard, Tier
from contracts.ports import resolve_output_model
from jhp.cv.fact_gate import gate_payload
from jhp.cv.facts import prompt_block
from jhp.cv.prompts import tailor_request
from jhp.cv.slots import parse_slots
from jhp.llm.prompts import PromptLibrary

HARNESS = Path(__file__).resolve().parents[3] / "tests" / "e2e" / "fakes"
POSTING = ("Machine Learning Engineer\nAcme Example Ltd, Dubai (hybrid)\n\nBuild and ship ranking models for the marketplace.\n"
           "Python, PyTorch and SQL are required, plus 3+ years of production experience.")
CV = ("Jane Doe, AI Engineer, Dubai\nBuilt and served ranking models in Python and PyTorch for a marketplace.\n"
      "Reduced inference latency by batching requests across three services.")
FACTS = ("Confirmed facts (cite by id):\n[7] bullet: {\"text\": \"Built and served ranking models in Python and PyTorch for a marketplace.\"}\n"
         "[9] bullet: {\"text\": \"Reduced inference latency by batching.\"}")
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


def test_evaluate_cites_a_line_of_the_candidate_fact_sheet(fake_llm):
    from datetime import date

    from jhp.scoring.factsheet import build_fact_sheet
    sheet = build_fact_sheet([{"id": 7, "kind": "bullet", "status": "confirmed", "data": {"text": "Built ranking models in Python."}}], date(2026, 12, 1))
    req = request("evaluate", POSTING, {"profile_summary": "x"}).model_copy(update={"prefix_blocks": ["x", sheet.text]})
    parsed = complete(fake_llm, req).parsed
    assert parsed.requirements[0].fact_ids == parsed.strengths[0].fact_ids == [7]
    assert {e.quote for d in parsed.dimensions for e in d.evidence if e.source == "profile"} == {"Built ranking models in Python."}


def test_evaluate_skips_the_scorers_company_role_header(fake_llm):
    framed = "Company: Acme Example Ltd\nRole: Machine Learning Engineer\nLocation: Dubai\n\n" + POSTING
    quotes = [e.quote for d in complete(fake_llm, request("evaluate", framed, {"profile_summary": "x"})).parsed.dimensions for e in d.evidence]
    assert quotes and all(q in POSTING and not q.startswith("Company:") for q in quotes)


def test_parse_cv_facts_quote_the_cv_verbatim(fake_llm):
    result = complete(fake_llm, request("parse_cv", CV))
    assert result.parsed.facts and all(f.source_quote in CV for f in result.parsed.facts)


def test_tailor_reorders_the_first_entrys_bullets_using_only_cited_confirmed_wording(fake_llm):
    slots = ("CV slots (the only editable parts; ids are stable):\nsummary-0: Engineer.\nentry exp-0: Applied ML Engineer | Acme\n"
             "  exp-0-b1: Built and served ranking models in Python and PyTorch for a marketplace.\n"
             "  exp-0-b2: Reduced inference latency by batching.\nentry exp-1: Analyst | Beta\n  exp-1-b1: Something else entirely.")
    req = request("tailor", POSTING, {"facts_block": FACTS, "slots_block": "x"}).model_copy(update={"prefix_blocks": [FACTS, slots]})
    parsed = complete(fake_llm, req).parsed
    [entry] = parsed.entries
    assert entry.entry_id == "exp-0" and [b.slot_id for b in entry.bullets] == ["exp-0-b2", "exp-0-b1"]
    assert [b.fact_ids for b in entry.bullets] == [[9], [7]] and parsed.summary is None


def test_tailor_reorders_the_harness_cv_and_the_real_gate_accepts_it(fake_llm):
    """The first entry of that CV has one bullet: the fake used to give up there, so the end-to-end run never tailored."""
    smap = parse_slots((HARNESS.parents[2] / "backend/tests/fixtures/base_cv.tex").read_text(encoding="utf-8"))
    assert len(smap.entries[0].bullets) == 1
    facts = [FactCard(id=n, kind="bullet", data={"text": b.text}, source_quote=b.text, status="confirmed", provenance="cv_quote")
             for n, b in enumerate(smap.bullet_slots, start=1)]
    parsed = complete(fake_llm, tailor_request(prompt_block(facts), smap, "Acme", "Engineer", POSTING)).parsed
    outcome = gate_payload(parsed, smap, facts)
    assert outcome.edits == 0 and outcome.rearranged and not outcome.use_base


def test_tailor_without_matching_facts_is_the_identity_edit(fake_llm):
    parsed = complete(fake_llm, request("tailor", POSTING, {"facts_block": FACTS, "slots_block": "summary-0: x"})).parsed
    assert parsed.summary is None and parsed.entries == [] and parsed.skills == []


@pytest.mark.parametrize("name", ["answers", "outreach", "cover"])
def test_drafts_cite_a_confirmed_fact_and_reuse_its_words(fake_llm, name):
    parsed = complete(fake_llm, request(name, POSTING, {"facts_block": FACTS})).parsed
    assert 7 in (parsed.fact_ids if hasattr(parsed, "fact_ids") else parsed.answers[0].fact_ids)
    text = parsed.body if name == "outreach" else parsed.paragraphs[0] if name == "cover" else parsed.answers[0].answer
    assert text == "Built and served ranking models in Python and PyTorch for a marketplace."  # the card's words, not its JSON
