import pytest
from jhp.scoring.gates import declared_languages, language_code, resolve_gates

TEXT = (
    "Build ranking models. Fluent Polish is required to talk to the Warsaw team. "
    "Only citizens may apply: 'must be a citizen of the UAE'. We sponsor visas for engineers."
)


def resolve(make_eval, make_profile, patch=None, *, text=TEXT, location_reason=None, visa_signal="none", **profile):
    return resolve_gates(make_eval(**(patch or {})), posting_text=text, profile=make_profile(**profile),
                         location_reason=location_reason, visa_signal=visa_signal)


def test_all_pass_on_the_fixture(make_eval, make_profile):
    result = resolve(make_eval, make_profile)
    assert not result.vetoed
    assert result.gates["language"].verdict == "PASS"


def test_silence_is_not_permission_and_not_a_restriction(make_eval, make_profile):
    text = "Build ranking models in Dubai. Python and SQL."
    patch = {"gates": {"eligibility": {"verdict": "PASS", "quote": None}, "work_auth": {"verdict": "PASS", "quote": None}}}
    needs = resolve(make_eval, make_profile, patch, text=text, visa="needs employer visa")
    assert needs.gates["eligibility"].verdict == "PASS" and needs.gates["work_auth"].verdict == "FLAG"
    assert not needs.vetoed and needs.held == ()  # the open question is shown, the job is not held back
    # a citizen (no permit needed) is not held to this
    citizen = resolve(make_eval, make_profile, patch)
    assert citizen.gates["eligibility"].verdict == "PASS"


def test_a_verifying_quote_makes_a_pass_verified(make_eval, make_profile):
    patch = {"gates": {"work_auth": {"verdict": "PASS", "quote": "We sponsor visas for engineers"}}}
    gate = resolve(make_eval, make_profile, patch, visa="needs employer visa").gates["work_auth"]
    assert gate.verdict == "PASS" and gate.verified


def test_fail_needs_a_real_quote(make_eval, make_profile):
    real = {"gates": {"eligibility": {"verdict": "FAIL", "quote": "must be a citizen of the UAE", "note": "citizens only"}}}
    fake = {"gates": {"eligibility": {"verdict": "FAIL", "quote": "invented sentence not in the posting", "note": "x"}}}
    assert resolve(make_eval, make_profile, real).gates["eligibility"].verdict == "FAIL"
    forged = resolve(make_eval, make_profile, fake).gates["eligibility"]
    assert forged.verdict == "FLAG" and "invented" not in forged.quote  # TEXT does restrict: the real sentence is shown
    silent = resolve(make_eval, make_profile, fake, text="Build ranking models in Dubai.")
    assert silent.gates["eligibility"].verdict == "FLAG" and silent.gates["eligibility"].quote is None and silent.held == ()
    assert not resolve(make_eval, make_profile, fake).vetoed


def test_undeclared_language_fail(make_eval, make_profile):
    patch = {"gates": {"language": {"verdict": "PASS", "required": ["pl"]}}}
    result = resolve(make_eval, make_profile, patch)
    assert result.gates["language"].verdict == "FAIL" and result.gates["language"].source == "code"
    assert result.missing_languages == ("pl",) and result.vetoed


def test_declared_language_passes_and_names_are_normalised(make_eval, make_profile):
    patch = {"gates": {"language": {"verdict": "PASS", "required": ["English", "AR"]}}}
    assert resolve(make_eval, make_profile, patch, languages=["English (B2)", "arabic (native)"]).gates["language"].verdict == "PASS"


def test_language_not_named_in_the_posting_is_only_a_flag(make_eval, make_profile):
    patch = {"gates": {"language": {"verdict": "PASS", "required": ["ja"]}}}
    assert resolve(make_eval, make_profile, patch).gates["language"].verdict == "FLAG"


def test_no_declared_languages_cannot_fail(make_eval, make_profile):
    patch = {"gates": {"language": {"verdict": "PASS", "required": ["pl"]}}}
    assert resolve(make_eval, make_profile, patch, languages=[]).gates["language"].verdict == "FLAG"


def test_location_filter_decides_the_location_gate(make_eval, make_profile):
    result = resolve(make_eval, make_profile, location_reason="skipped_location_region")
    assert result.gates["location"].verdict == "FAIL" and result.gates["location"].source == "code"
    assert result.vetoed


def test_negative_sponsorship_fails_work_auth_only_for_someone_who_needs_it(make_eval, make_profile):
    needs = resolve(make_eval, make_profile, visa="needs employer visa", visa_signal="negative")
    assert needs.gates["work_auth"].verdict == "FAIL"
    assert resolve(make_eval, make_profile, visa_signal="negative").gates["work_auth"].verdict != "FAIL"


def test_flags_are_listed(make_eval, make_profile):
    patch = {"gates": {"location": {"verdict": "FLAG", "quote": None}}}
    assert resolve(make_eval, make_profile, patch).flagged == ("location", "work_auth")  # the fixture already flags work_auth


@pytest.mark.parametrize(("text", "code"), [("English (C1)", "en"), ("EN", "en"), ("arabic", "ar"), ("Mandarin", "zh"), ("Klingon", "klingon")])
def test_language_code(text, code):
    assert language_code(text) == code


def test_declared_languages(make_profile):
    assert declared_languages(make_profile(languages=["English (C1)", "Hindi"])) == {"en", "hi"}


def test_as_json_has_every_gate(make_eval, make_profile):
    assert set(resolve(make_eval, make_profile).as_json()) == {"eligibility", "language", "location", "work_auth", "experience", "education"}


# ---- review item 2: silence is not permission, for real ----------------------------------------------------------

def test_an_irrelevant_quote_does_not_verify_a_permit_pass(make_eval, make_profile):
    text = "Build ranking models in Dubai. Python and SQL. Hybrid role in the Dubai office."
    patch = {"gates": {"eligibility": {"verdict": "PASS", "quote": "Dubai office"},
                       "work_auth": {"verdict": "PASS", "quote": "Hybrid role in the Dubai office"}}}
    result = resolve(make_eval, make_profile, patch, text=text, visa="needs employer visa")
    assert result.gates["work_auth"].verdict == "FLAG"
    assert result.gates["eligibility"].quote is None and not result.gates["eligibility"].verified


@pytest.mark.parametrize("quote", ["We sponsor visas for engineers", "work permit sponsorship available",
                                   "\u0646\u0642\u062f\u0645 \u0643\u0641\u0627\u0644\u0629 \u0627\u0644\u062a\u0623\u0634\u064a\u0631\u0629 \u0644\u0644\u0645\u0647\u0646\u062f\u0633\u064a\u0646"])
def test_a_real_work_authorisation_quote_keeps_the_pass(make_eval, make_profile, quote):
    patch = {"gates": {"work_auth": {"verdict": "PASS", "quote": quote}}}
    gate = resolve(make_eval, make_profile, patch, text=f"Role description. {quote}. More text.", visa="needs employer visa").gates["work_auth"]
    assert gate.verdict == "PASS" and gate.verified


def test_a_short_permit_quote_is_not_enough(make_eval, make_profile):
    patch = {"gates": {"work_auth": {"verdict": "PASS", "quote": "visa ok"}}}
    assert resolve(make_eval, make_profile, patch, text="Visa ok for everyone", visa="needs visa").gates["work_auth"].verdict == "FLAG"


def test_minimum_quote_length_is_pinned():
    from jhp.scoring.schema import MIN_QUOTE_CHARS, quote_in
    assert MIN_QUOTE_CHARS == 8
    assert not quote_in("role", "This role is great")
    assert not quote_in("Dubai", "Office in Dubai")
    assert quote_in("Dubai office", "Hybrid in the Dubai office")


# ---- re-review S-b: lexical permit words are not permission ----------------------------------------------------------

@pytest.mark.parametrize("quote", [
    "We do not sponsor visas", "Visa sponsorship is not available",
    "Candidates must be a citizen of the UAE", "Applicants cannot require a visa from us", "Citizens and permanent residents only",
])
def test_refusals_do_not_make_a_pass(make_eval, make_profile, quote):
    patch = {"gates": {"eligibility": {"verdict": "PASS", "quote": quote}, "work_auth": {"verdict": "PASS", "quote": quote}}}
    result = resolve(make_eval, make_profile, patch, text=f"Role. {quote}. More.", visa="needs employer visa")
    assert result.gates["eligibility"].verdict == "FLAG" and result.gates["work_auth"].verdict == "FLAG"
    assert result.held == ("eligibility",)


@pytest.mark.parametrize("quote", ["No visa needed to apply online", "We accept Visa card payments"])
def test_misleading_visa_words_do_not_make_a_work_auth_pass(make_eval, make_profile, quote):
    patch = {"gates": {"eligibility": {"verdict": "PASS", "quote": quote}, "work_auth": {"verdict": "PASS", "quote": quote}}}
    result = resolve(make_eval, make_profile, patch, text=f"Role. {quote}. More.", visa="needs employer visa")
    assert result.gates["work_auth"].verdict == "FLAG" and result.held == ()


@pytest.mark.parametrize(("quote", "verdict"), [("visa support", "PASS"), ("visa suppor", "FLAG"), ("sponsored.", "FLAG")])
def test_the_permit_quote_length_is_pinned_at_12(make_eval, make_profile, quote, verdict):
    from jhp.scoring.gates import PERMIT_QUOTE_MIN_CHARS
    assert PERMIT_QUOTE_MIN_CHARS == 12
    patch = {"gates": {"work_auth": {"verdict": "PASS", "quote": quote}}}
    gate = resolve(make_eval, make_profile, patch, text=f"We offer {quote} to hires.", visa="needs employer visa").gates["work_auth"]
    assert gate.verdict == verdict
