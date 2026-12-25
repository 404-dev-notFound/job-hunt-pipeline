import pytest
from jhp.scoring.evaluate import EvalContext, cap_requirements, sanitize_model_text, score_evaluation

from tests.scoring.conftest import SHEET

TEXT = "Build and ship ranking models. Python, PyTorch, SQL. 3+ years of experience. Office in Dubai, hybrid."
BRIEF = "Machine learning engineer with PyTorch production experience.\n\n" + SHEET.text


def ctx(make_profile, **kw):
    return EvalContext(posting_text=TEXT, profile=make_profile(), profile_brief=BRIEF, sheet=SHEET, **kw)


def test_fixture_scores_in_code(make_eval, make_profile):
    result = score_evaluation(make_eval(), ctx(make_profile))
    # skills 84, experience 75, culture 70 (verified quote, kept), career 88, comp 72 -> 79.49 -> 79, all computed
    # by code; the fixture's comp_not_disclosed flag is information only and costs nothing
    assert result.record.fit_100 == 79 and result.record.penalties == 0
    assert result.record.band == "apply" and result.record.score_5 == 4.0  # the band follows the displayed score
    assert result.record.verdict == "Apply"


def test_fabricated_quote_demotes_dimension(make_eval, make_profile):
    patch = {"dimensions": [
        {"id": "skills_match", "score_0_100": 95, "evidence_level": "supported", "rationale": "x",
         "evidence": [{"quote": "10 years of Rust at a hyperscaler", "source": "jd"}]},
        {"id": "experience_level", "score_0_100": 75, "evidence_level": "partial", "rationale": "x", "evidence": []},
        {"id": "culture_behavioral", "score_0_100": 70, "evidence_level": "unknown", "rationale": "x", "evidence": []},
        {"id": "career_direction", "score_0_100": 88, "evidence_level": "supported", "rationale": "x", "evidence": []},
        {"id": "compensation", "score_0_100": 72, "evidence_level": "supported", "rationale": "x", "evidence": []},
    ]}
    honest = make_eval()
    from contracts.models import Evaluation
    data = honest.model_dump(mode="json")
    data["dimensions"] = patch["dimensions"]
    forged = Evaluation.model_validate(data)
    result = score_evaluation(forged, ctx(make_profile))
    assert result.dropped_quotes == 1
    assert result.dimensions["skills_match"] == (95, "unknown")
    assert result.record.confidence != "high"
    clean = score_evaluation(honest, ctx(make_profile))
    assert result.record.fit_100 < 95 and clean.dropped_quotes == 0


def test_real_quote_is_kept(make_eval, make_profile):
    assert score_evaluation(make_eval(), ctx(make_profile)).dimensions["skills_match"] == (84, "supported")


def test_profile_quotes_verify_against_the_profile_brief(make_eval, make_profile):
    from contracts.models import Evaluation
    data = make_eval().model_dump(mode="json")
    data["dimensions"][0]["evidence"] = [{"quote": "PyTorch production experience", "source": "profile"}]
    assert score_evaluation(Evaluation.model_validate(data), ctx(make_profile)).dropped_quotes == 0
    data["dimensions"][0]["evidence"] = [{"quote": "PyTorch production experience", "source": "jd"}]
    assert score_evaluation(Evaluation.model_validate(data), ctx(make_profile)).dropped_quotes == 1


def test_inferred_never_critical(make_eval):
    from contracts.models import Evaluation
    data = make_eval().model_dump(mode="json")
    data["requirements"] = [
        {"requirement": "Kubernetes", "jd_quote": "x", "importance": "critical", "evidence_tier": "inferred", "match": "no", "fact_ids": []},
        {"requirement": "Python", "jd_quote": "Python", "importance": "high", "evidence_tier": "stated", "match": "yes", "fact_ids": []},
    ]
    capped = cap_requirements(Evaluation.model_validate(data))
    assert [r.importance for r in capped] == ["meaningful", "high"]


def test_inferred_hard_flag_cannot_stop_a_job(make_eval, make_profile):
    from contracts.models import Evaluation
    data = make_eval().model_dump(mode="json")
    data["risk_flags"] = [{"code": "security_clearance", "severity": "hard", "quote": None}]
    result = score_evaluation(Evaluation.model_validate(data), ctx(make_profile))
    assert result.risk_flags[0].severity == "soft"
    assert result.record.verdict != "Skip (flag)"
    data["risk_flags"] = [{"code": "security_clearance", "severity": "hard", "quote": "3+ years of experience"}]
    assert score_evaluation(Evaluation.model_validate(data), ctx(make_profile)).record.verdict == "Skip (flag)"


def test_gate_fail_skip_number_unchanged(make_eval, make_profile):
    ok = score_evaluation(make_eval(), ctx(make_profile))
    failed = score_evaluation(make_eval(), ctx(make_profile, location_reason="skipped_location"))
    assert failed.record.verdict == "Skip (gate)" and failed.gates.vetoed
    assert (failed.record.fit_100, failed.record.score_5, failed.record.band) == (ok.record.fit_100, ok.record.score_5, ok.record.band)


def test_soft_flags_cost_points_once_per_code(make_eval, make_profile):
    from contracts.models import Evaluation
    base = score_evaluation(make_eval(), ctx(make_profile))
    data = make_eval().model_dump(mode="json")
    data["risk_flags"] = [{"code": "repost", "severity": "soft", "quote": None}, {"code": "repost", "severity": "soft", "quote": None},
                          {"code": "stale_posting", "severity": "soft", "quote": None}]
    result = score_evaluation(Evaluation.model_validate(data), ctx(make_profile))
    assert result.record.penalties == 20 and base.record.penalties == 0


def test_unadvertised_comp_is_dropped_and_weights_renormalised(make_eval, make_profile):
    from contracts.models import Evaluation
    data = make_eval().model_dump(mode="json")
    data["posting"]["advertised_comp"] = None
    result = score_evaluation(Evaluation.model_validate(data), ctx(make_profile))
    assert "compensation" not in result.record.weights_used
    assert sum(result.record.weights_used.values()) == pytest.approx(100)


def test_suspicious_legitimacy_means_research_first(make_eval, make_profile):
    from contracts.models import Evaluation
    data = make_eval().model_dump(mode="json")
    data["legitimacy"]["tier"] = "suspicious"
    assert score_evaluation(Evaluation.model_validate(data), ctx(make_profile)).record.verdict == "Research first"


def test_high_severity_guard_result_requires_review(make_eval, make_profile):
    result = score_evaluation(make_eval(), ctx(make_profile, guard_severity="high"))
    assert result.review_required and result.record.verdict == "Review" and result.record.confidence != "high"


def test_work_auth_flag_alone_does_not_hold_a_job_back(make_eval, make_profile):
    result = score_evaluation(make_eval(), ctx(make_profile))
    assert result.gates.gates["work_auth"].verdict == "FLAG"
    assert not result.review_required


def test_model_prose_loses_links_emails_and_invisible_characters():
    dirty = "Great fit. Apply at https://evil.example/x or mail attacker@evil.example\u200b now. " + "x" * 700
    clean = sanitize_model_text(dirty)
    assert "evil.example" not in clean and "\u200b" not in clean and len(clean) <= 600
    assert "[link removed]" in clean and "[address removed]" in clean


# ---- review item 1: the evidence level is computed in code ------------------------------------------------------

def bare_dims(make_eval, **scores):
    """Evaluation whose dimensions the model claims `supported` with NO evidence at all."""
    from contracts.models import Evaluation
    data = make_eval(bare=True).model_dump(mode="json")
    data["risk_flags"] = []
    data["dimensions"] = [{"id": d, "score_0_100": scores.get(d, 100), "evidence_level": "supported", "rationale": "x", "evidence": []}
                          for d in ("skills_match", "experience_level", "culture_behavioral", "career_direction", "compensation")]
    return Evaluation.model_validate(data)


def test_supported_without_a_quote_is_capped_not_rewarded(make_eval, make_profile):
    result = score_evaluation(bare_dims(make_eval), ctx(make_profile))
    assert all(level == "unknown" for _, level in result.dimensions.values())
    assert result.record.fit_100 <= 60 and result.record.band in {"consider", "skip"}
    assert result.record.verdict != "Strong apply" and result.record.confidence == "low"


def test_duplicate_dimension_ids_are_rejected(make_eval, make_profile):
    """The contract rejects this shape at validation; the scorer still refuses it if one is built around the model."""
    from contracts.models import Evaluation
    from jhp.scoring.weights import ScoreInputError
    first = make_eval().dimensions[0]
    built = make_eval().model_copy(update={"dimensions": [first.model_copy(update={"score_0_100": 0}),
                                                          first.model_copy(update={"score_0_100": 100})]})
    with pytest.raises(ScoreInputError, match="duplicate"):
        score_evaluation(built, ctx(make_profile))
    data = make_eval().model_dump(mode="json")
    data["dimensions"] = [dict(data["dimensions"][0], score_0_100=0), dict(data["dimensions"][0], score_0_100=100)]
    with pytest.raises(ValueError):
        Evaluation.model_validate(data)


def test_a_missing_dimension_is_unknown_and_capped_not_renormalised_away(make_eval, make_profile):
    """Defence in depth: a four-entry list cannot pass the contract, but the scorer still caps what it does not see."""
    base = make_eval()
    only_skills = base.dimensions[0].model_copy(update={"score_0_100": 100})
    built = base.model_copy(update={"dimensions": [only_skills]})
    result = score_evaluation(built, ctx(make_profile))
    assert result.dimensions["career_direction"] == (60, "unknown")
    assert set(result.record.weights_used) >= {"skills_match", "experience_level", "culture_behavioral", "career_direction"}
    assert result.record.fit_100 < 80  # one perfect dimension cannot carry the score


def test_a_posting_that_advertises_no_pay_still_drops_only_compensation(make_eval, make_profile):
    from contracts.models import Evaluation
    data = make_eval().model_dump(mode="json")
    data["posting"]["advertised_comp"] = None
    result = score_evaluation(Evaluation.model_validate(data), ctx(make_profile))
    assert "compensation" not in result.record.weights_used and "career_direction" in result.record.weights_used


def test_verified_evaluation_keeps_only_verified_quotes_and_the_levels_computed_in_code(make_eval, make_profile):
    from contracts.models import Evaluation
    from jhp.scoring.evaluate import verified_evaluation

    data = make_eval().model_dump(mode="json")
    data["dimensions"][0]["evidence"] = [{"quote": "Python, PyTorch, SQL", "source": "jd"}, {"quote": "Python, PyTorch and SQL in production", "source": "profile"},
                                         {"quote": "10 years of Rust at a hyperscaler", "source": "jd"}]
    data["dimensions"][1]["evidence"] = [{"quote": "never written in the posting at all", "source": "jd"}]
    data["dimensions"][1]["evidence_level"] = "supported"  # the model's claim, no verified quote behind it
    model_output = Evaluation.model_validate(data)
    context = ctx(make_profile)
    outcome = score_evaluation(model_output, context)
    stored = verified_evaluation(model_output, outcome)
    by_id = {d.id: d for d in stored.dimensions}
    assert [e.quote for e in by_id["skills_match"].evidence] == ["Python, PyTorch, SQL", "Python, PyTorch and SQL in production"]
    assert by_id["skills_match"].evidence_level == "partial"  # one of three quotes dropped: never `supported`
    assert by_id["experience_level"].evidence == [] and by_id["experience_level"].evidence_level == "unknown"
    assert type(stored).model_validate_json(stored.model_dump_json()) == stored  # a valid contract VerifiedEvaluation


def test_verified_evaluation_applies_the_code_caps_and_strips_links_from_model_prose(make_eval, make_profile):
    from jhp.scoring.evaluate import verified_evaluation

    data = make_eval().model_dump(mode="json")
    data["requirements"][0]["evidence_tier"] = "inferred"
    data["requirements"][0]["importance"] = "critical"
    data["risk_flags"] = [{"code": "comp_not_disclosed", "severity": "hard", "quote": "a quote that is not in the posting"}]
    data["strengths"][0]["text"] = "Great fit, see https://evil.example/x or mail hr@evil.example"
    data["dimensions"][0]["rationale"] = "Details at www.evil.example/page"
    from contracts.models import Evaluation
    model_output = Evaluation.model_validate(data)
    stored = verified_evaluation(model_output, score_evaluation(model_output, ctx(make_profile)))
    assert stored.requirements[0].importance == "meaningful"
    assert [(f.code, f.severity) for f in stored.risk_flags] == [("comp_not_disclosed", "soft")]
    blob = stored.model_dump_json()
    assert "evil.example" not in blob and "[link removed]" in blob and "[address removed]" in blob
