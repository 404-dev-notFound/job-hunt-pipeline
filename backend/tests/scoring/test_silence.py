"""A posting that does not say something is never penalised or held back for it; an explicit statement still is.

The model output here has the shape a real run produced (gemini-3.1-flash-lite, evaluate-v2, 20 postings): eligibility
PASS without a quote, work_auth FLAG "does not mention", and unquoted soft flags visa_not_offered + comp_not_disclosed.
Company, text and numbers are made up."""
import json

import pytest
from contracts.models import Evaluation, Profile, TriageOutput
from jhp.scoring.evaluate import EvalContext, score_evaluation, verified_evaluation
from jhp.scoring.permits import find_permit_refusal
from jhp.scoring.triage import compute_triage_5, drop_silence

from tests.scoring.conftest import FACT_QUOTES, SHEET

BRIEF = "AI engineer who ships retrieval systems in production. Visa situation: Needs employer visa sponsorship"
SILENT = ("Build and ship retrieval agents. Python, FastAPI, SQL. 2+ years of experience. Curious, direct team. "
          "Office in Dubai. Competitive salary and eligibility for equity.")
REFUSAL = "We are unable to provide visa sponsorship for this role."
pytestmark = pytest.mark.anyio
NEEDS_VISA = {"visa": "Needs employer visa sponsorship"}


def real_shape(make_eval, *, flags=None, gates=None):
    data = make_eval(bare=True).model_dump(mode="json")
    data["posting"]["advertised_comp"] = None
    quotes = {"skills_match": (85, "Python, FastAPI, SQL"), "experience_level": (75, "2+ years of experience"),
              "culture_behavioral": (80, "Curious, direct team"), "career_direction": (90, "Build and ship retrieval agents")}
    data["dimensions"] = [{"id": d, "score_0_100": s, "evidence_level": "supported", "rationale": "x",
                           "evidence": [{"quote": q, "source": "jd"}, *([{"quote": FACT_QUOTES[d], "source": "profile"}] if d in FACT_QUOTES else [])]}
                          for d, (s, q) in quotes.items()]
    data["dimensions"].append({"id": "compensation", "score_0_100": 0, "evidence_level": "unknown", "rationale": "x", "evidence": []})
    data["gates"] = {
        "eligibility": {"verdict": "PASS", "note": "No restriction found.", "quote": None},
        "language": {"verdict": "PASS", "note": "English.", "quote": None, "required": ["en"]},
        "location": {"verdict": "PASS", "note": "Dubai is a target location.", "quote": None},
        "work_auth": {"verdict": "FLAG", "note": "The posting does not mention visa sponsorship.", "quote": None}, **(gates or {})}
    data["risk_flags"] = flags if flags is not None else [flag("visa_not_offered"), flag("comp_not_disclosed")]
    return Evaluation.model_validate(data)


def flag(code, quote=None, severity="soft"):
    return {"code": code, "severity": severity, "quote": quote}


def run(evaluation, make_profile, text=SILENT, visa_signal="none", **profile):
    context = EvalContext(posting_text=text, profile=make_profile(**(profile or NEEDS_VISA)), profile_brief=BRIEF + "\n\n" + SHEET.text, sheet=SHEET, visa_signal=visa_signal)
    return score_evaluation(evaluation, context)


# ---- silence ---------------------------------------------------------------------------------------------------------

def test_a_posting_silent_on_visa_and_pay_gets_no_penalty_and_no_review(make_eval, make_profile):
    result = run(real_shape(make_eval), make_profile)
    assert result.record.penalties == 0 and not result.review_required
    assert (result.record.fit_100, result.record.verdict) == (83, "Apply")


def test_silence_stays_visible_to_the_user(make_eval, make_profile):
    evaluation = real_shape(make_eval)
    result = run(evaluation, make_profile)
    assert result.gates.gates["work_auth"].verdict == "FLAG"
    assert [f.code for f in verified_evaluation(evaluation, result).risk_flags] == ["visa_not_offered", "comp_not_disclosed"]


@pytest.mark.parametrize("verdict", ["FLAG", "FAIL"])
def test_an_eligibility_concern_without_a_quote_does_not_hold_a_silent_posting(make_eval, make_profile, verdict):
    gates = {"eligibility": {"verdict": verdict, "note": "Sponsorship is not mentioned.", "quote": None}}
    result = run(real_shape(make_eval, gates=gates), make_profile)
    assert result.gates.gates["eligibility"].verdict == "FLAG" and not result.gates.vetoed
    assert not result.review_required and result.record.verdict == "Apply"


@pytest.mark.parametrize("quote", ["No sponsorship is offered to anyone", "Competitive salary and eligibility for equity"])
def test_a_visa_flag_with_an_invented_or_irrelevant_quote_is_ignored(make_eval, make_profile, quote):
    assert run(real_shape(make_eval, flags=[flag("visa_not_offered", quote)]), make_profile).record.penalties == 0


def test_an_unverified_hard_visa_flag_neither_stops_nor_costs(make_eval, make_profile):
    result = run(real_shape(make_eval, flags=[flag("visa_not_offered", "invented refusal sentence", "hard")]), make_profile)
    assert result.risk_flags[0].severity == "soft" and result.record.penalties == 0 and result.record.verdict == "Apply"


@pytest.mark.parametrize("severity", ["soft", "hard"])
def test_undisclosed_pay_is_information_only_even_with_a_quote(make_eval, make_profile, severity):
    result = run(real_shape(make_eval, flags=[flag("comp_not_disclosed", "Competitive salary", severity)]), make_profile)
    assert result.record.penalties == 0 and result.record.verdict == "Apply"
    assert [(f.code, f.severity) for f in result.risk_flags] == [("comp_not_disclosed", "soft")]


def test_other_soft_flags_still_cost_points(make_eval, make_profile):
    flags = [flag("visa_not_offered"), flag("comp_not_disclosed"), flag("seniority_mismatch"), flag("contract_only")]
    assert run(real_shape(make_eval, flags=flags), make_profile).record.penalties == 20


# ---- explicit statements ---------------------------------------------------------------------------------------------

def test_a_quoted_refusal_costs_points_and_is_held_for_review(make_eval, make_profile):
    result = run(real_shape(make_eval, flags=[flag("visa_not_offered", REFUSAL)]), make_profile, text=f"{SILENT} {REFUSAL}")
    assert result.record.penalties == 10 and result.record.verdict == "Review"


def test_a_refusal_the_model_missed_is_still_held_with_the_sentence_as_evidence(make_eval, make_profile):
    result = run(real_shape(make_eval, flags=[]), make_profile, text=f"{SILENT} {REFUSAL}")
    gate = result.gates.gates["eligibility"]
    assert (gate.verdict, gate.verified, gate.source) == ("FLAG", True, "code") and "visa sponsorship" in gate.quote
    assert result.record.verdict == "Review"


def test_a_refusal_quoted_as_an_offer_does_not_pass(make_eval, make_profile):
    trimmed = {"verdict": "PASS", "note": "Sponsored.", "quote": "provide visa sponsorship"}
    result = run(real_shape(make_eval, flags=[], gates={"eligibility": trimmed, "work_auth": trimmed}), make_profile, text=f"{SILENT} {REFUSAL}")
    assert result.gates.flagged == ("eligibility", "work_auth") and result.record.verdict == "Review"


def test_a_quoted_eligibility_fail_and_the_sponsorship_keywords_still_skip(make_eval, make_profile):
    text = f"{SILENT} Applicants must be a citizen of the UAE."
    fail = {"eligibility": {"verdict": "FAIL", "note": "citizens only", "quote": "must be a citizen of the UAE"}}
    assert run(real_shape(make_eval, gates=fail), make_profile, text=text).record.verdict == "Skip (gate)"
    assert run(real_shape(make_eval), make_profile, visa_signal="negative").record.verdict == "Skip (gate)"


def test_a_paraphrased_fail_is_held_when_the_posting_does_restrict_who_may_apply(make_eval, make_profile):
    text = f"{SILENT} This role is open only to UAE nationals."
    fail = {"eligibility": {"verdict": "FAIL", "note": "nationals only", "quote": "only UAE nationals may apply here"}}
    for profile in (NEEDS_VISA, {"languages": ["English"]}):  # also for a user who wrote no permit note
        assert run(real_shape(make_eval, gates=fail), make_profile, text=text, **profile).record.verdict == "Review"


def test_a_quoted_eligibility_flag_is_held(make_eval, make_profile):
    gates = {"eligibility": {"verdict": "FLAG", "note": "degree", "quote": "2+ years of experience"}}
    assert run(real_shape(make_eval, gates=gates), make_profile).record.verdict == "Review"


def test_a_refusal_does_not_touch_someone_who_needs_no_permit(make_eval, make_profile):
    result = run(real_shape(make_eval, flags=[]), make_profile, text=f"{SILENT} {REFUSAL}", languages=["English"])
    assert result.record.verdict == "Apply"


def test_the_stored_evaluation_shows_the_resolved_gates(make_eval, make_profile):
    passes = {"work_auth": {"verdict": "PASS", "note": "Fine, see https://evil.example/x", "quote": None}}
    evaluation = real_shape(make_eval, flags=[], gates=passes)
    silent = verified_evaluation(evaluation, run(evaluation, make_profile)).gates
    assert (silent.eligibility.verdict, silent.work_auth.verdict) == ("PASS", "FLAG") and silent.language.required == ["en"]
    held = verified_evaluation(evaluation, run(evaluation, make_profile, text=f"{SILENT} {REFUSAL}")).gates
    assert held.eligibility.verdict == "FLAG" and held.eligibility.quote and held.eligibility.quote in f"{SILENT} {REFUSAL}"
    no_permit = verified_evaluation(evaluation, run(evaluation, make_profile, languages=["English"])).gates
    assert no_permit.work_auth.verdict == "PASS" and "evil.example" not in no_permit.work_auth.note


# ---- the wording rule ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("sentence", [
    REFUSAL, "No visa sponsorship.", "We do not currently offer visa sponsorship", "We can\u2019t sponsor visas at this time",
    "Visa sponsorship is not available", "Visa Sponsorship: Not Available.", "Sponsorship will not be provided", "Work permits cannot be provided",
    "You must have the right to work in the UK", "Applicants must already be authorized to work in the United States",
    "Candidates must hold a valid UAE residence visa", "Must be a U.S. citizen", "UAE nationals only", "Open only to Saudi nationals",
    "This role is restricted to EU citizens", "Candidates on their own visa preferred", "Candidates who already hold a work permit",
    "Applicants cannot require a visa from us", "Citizens and permanent residents only",
    "\u0644\u0627 \u0646\u0642\u062f\u0645 \u0643\u0641\u0627\u0644\u0629", "\u0627\u0644\u0648\u0638\u064a\u0641\u0629 \u0644\u0644\u0645\u0648\u0627\u0637\u0646\u064a\u0646 \u0641\u0642\u0637",
])
def test_explicit_refusals_are_found(sentence):
    text = f"Great team in Dubai.\n{sentence}\nApply online"
    found = find_permit_refusal(text)
    assert found and found in text


@pytest.mark.parametrize("sentence", [
    "", "We sponsor visas for engineers", "Visa sponsorship is available", "No visa needed to apply online", "We accept Visa card payments",
    "No prior experience needed and visa sponsorship is provided", "No experience required, visa sponsorship provided",
    "We do not discriminate on the basis of race, citizenship, national origin or visa status",
    "We welcome candidates of all backgrounds and nationalities", "Competitive salary and eligibility for equity",
    "You must be a national leader in your field", "Must be able to work with international teams", "Not only do we sponsor visas",
    "No limit on visa sponsorship", "However, we aren't able to sponsor visas for every role and every candidate",
    "Must have a valid driving licence", "We do not require a work permit before you start",
])
def test_silence_offers_and_boilerplate_are_not_refusals(sentence):
    assert find_permit_refusal(f"Great team in Dubai.\n{sentence}\nApply online") is None


def test_a_long_refusal_is_cut_to_the_contract_quote_limit():
    assert len(find_permit_refusal("We do not sponsor visas " + "and more words " * 200)) <= 400


# ---- triage: the flags carry no quotes, so the posting itself decides ------------------------------------------------

def triage(**kw):
    base = dict(archetype_fit=5, comp_fit=None, location_fit=4, cv_match=4, soft_flags=["visa_not_offered", "comp_not_disclosed"],
                hard_dq="visa_not_offered", reason="r")
    return TriageOutput(**{**base, **kw})


def test_triage_ignores_visa_and_pay_flags_on_a_silent_posting():
    kept = drop_silence(triage(), SILENT)
    assert kept.soft_flags == [] and kept.hard_dq is None
    assert compute_triage_5(kept) == compute_triage_5(triage(soft_flags=[], hard_dq=None))


def test_triage_keeps_the_visa_verdict_on_an_explicit_refusal():
    kept = drop_silence(triage(), f"{SILENT} {REFUSAL}")
    assert kept.soft_flags == ["visa_not_offered"] and compute_triage_5(kept) <= 2.5


def test_triage_never_disqualifies_for_undisclosed_pay_and_keeps_other_codes():
    assert drop_silence(triage(hard_dq="comp_not_disclosed"), SILENT).hard_dq is None
    kept = drop_silence(triage(soft_flags=["repost"], hard_dq="location_mismatch"), SILENT)
    assert kept.soft_flags == ["repost"] and kept.hard_dq == "location_mismatch"


# ---- end to end through the real SqlScorer ---------------------------------------------------------------------------

@pytest.fixture
def profile():
    """The scorer's user here needs a work permit."""
    return Profile(target_titles=["machine learning engineer"], target_locations=["Dubai"], languages=["English"], **NEEDS_VISA)


async def test_a_silent_posting_is_triaged_evaluated_and_selected(ingest_job, scorer, router, make_eval):
    job_id = ingest_job(description_text=SILENT)
    router.answers["contracts.models.TriageOutput"] = triage(cv_match=3).model_dump(mode="json")
    router.answers["contracts.models.Evaluation"] = real_shape(make_eval).model_dump(mode="json")
    triaged = await scorer.triage(job_id)
    assert triaged.verdict == "Triage PASS" and triaged.penalties == 0
    assert (await scorer.evaluate(job_id)).verdict == "Apply"
    assert scorer.select_top(5) == [job_id]


async def test_an_explicit_refusal_is_never_selected(ingest_job, scorer, router, make_eval):
    job_id = ingest_job(description_text=f"{SILENT} {REFUSAL}")
    router.answers["contracts.models.Evaluation"] = json.loads(real_shape(make_eval, flags=[]).model_dump_json())
    assert (await scorer.evaluate(job_id)).verdict == "Review"
    assert scorer.select_top(5) == []
