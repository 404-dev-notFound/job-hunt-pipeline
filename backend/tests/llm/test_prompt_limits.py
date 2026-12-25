"""Gemini gets schemas without size limits, so every limit a model can break must be stated in the prompt itself."""
import pytest
from contracts.models import Tier

from jhp.cv import prompts as cv
from jhp.drafts.service import DraftService, _Job
from jhp.llm.prompts import SPECS, PromptLibrary
from jhp.onboarding.proposals import SYSTEM_PROMPT as PROPOSE

LIBRARY = PromptLibrary()
LIMITS = {
    "evaluate": ["at most 240 characters", "up to 6 verbatim quotes", "requirements (at most 12)", "at most 400 characters",
                 "at most 200 characters", "at most 12 fact_ids", "risk_flags (at most 12)", "up to 8", "at most 160 characters",
                 "at most 3 each", "at most 60 characters", "at most 80 characters", "exactly 5 entries"],
    "tailor": ["at most 400 characters", "1 to 12 fact_ids", "at most 12 bullets", "at most 24", "at most 40 items"],
    "parse_cv": ["snake_case", "at most 40 characters", "at most 20", "at most 300 facts", "at most 2000 characters", "at most 60 characters"],
    "answers": ["at most 4 answers", "at most 2000 characters", "at most 500 characters", "at most 12 fact_ids"],
    "outreach": ["at most 120 words", "at most 120 characters", "at most 12 fact_ids"],
    "cover": ["at most 350 words", "1 to 5 paragraphs", "at most 24 fact_ids"],
    "propose_template": ["at most 80 characters", "at most 60 characters", "at most 600 characters", "at most 20 role families"],
}
SENT = {"evaluate": LIBRARY.render("evaluate").system, "tailor": cv.TAILOR_SYSTEM, "parse_cv": cv.PARSE_SYSTEM,
        **{name: LIBRARY.render(name).system for name in ("answers", "outreach", "cover")}, "propose_template": PROPOSE}


@pytest.mark.parametrize("name", sorted(LIMITS))
def test_the_prompt_states_the_limits_of_its_output_model(name):
    assert [limit for limit in LIMITS[name] if limit not in SENT[name]] == []


def test_the_cv_prompt_asks_for_everything_in_the_cv():
    """Seen with the real API: a CV with a skills section and 26 bullet points gave 12 facts and no skill."""
    for wanted in ("Cover the whole CV", "for every bullet point", "for every line of a skills section",
                   "must be written inside the source_quote of the same fact"):
        assert wanted in cv.PARSE_SYSTEM


@pytest.mark.parametrize("name", ["answers", "outreach", "cover"])
def test_drafts_run_on_the_tier_their_spec_names(name):
    import asyncio
    from types import SimpleNamespace

    seen = []

    class Llm:
        async def complete(self, req):
            seen.append(req)
            return SimpleNamespace(parsed={}, model="m")

    job = _Job(SimpleNamespace(posting_text="text", company="Example", role="Engineer"), None, {}, "[F1] bullet: Example")
    service = SimpleNamespace(llm=Llm(), library=LIBRARY)
    model = SimpleNamespace(model_validate=lambda parsed: parsed)
    asyncio.run(DraftService._ask(service, name, model, job))
    assert seen[0].tier is SPECS[name].tier is Tier.TAILOR and seen[0].timeout_s == SPECS[name].timeout_s >= 90
    assert seen[0].max_output_tokens == SPECS[name].max_output_tokens <= 1500 and seen[0].prompt_version == LIBRARY.version(name)
