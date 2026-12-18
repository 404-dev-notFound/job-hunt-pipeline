import pytest
from jhp.scoring.evaluate import EvalContext, cap_requirements, sanitize_model_text, score_evaluation

TEXT = "Build and ship ranking models. Python, PyTorch, SQL. 3+ years of experience. Office in Dubai, hybrid."
BRIEF = "Machine learning engineer with PyTorch production experience."


def ctx(make_profile, **kw):
    return EvalContext(posting_text=TEXT, profile=make_profile(), profile_brief=BRIEF, **kw)


def test_fixture_scores_in_code(make_eval, make_profile):
    result = score_evaluation(make_eval(), ctx(make_profile))
    # skills 84, experience 75, culture 70 (unknown, capped to 60), career 88, comp 72 -> 78.19 -> 78, minus one
    # soft flag (10) = 68, all computed by code
    assert result.record.fit_100 == 68 and result.record.penalties == 10
    assert result.record.band == "consider" and result.record.score_5 == 3.4
    assert result.record.verdict in {"Consider", "Review"}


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
    assert [r["importance"] for r in capped] == ["meaningful", "high"]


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
    # the fixture's comp_not_disclosed soft flag is replaced, so compare absolute penalties
    result = score_evaluation(Evaluation.model_validate(data), ctx(make_profile))
    assert result.record.penalties == 20 and base.record.penalties == 10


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
