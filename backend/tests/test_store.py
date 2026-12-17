import json

import pytest

from store import Store


def cand(**overrides):
    base = {
        "source": "career-ops",
        "company": "Acme AI",
        "role": "AI Engineer",
        "location": "Dubai, UAE",
        "url": "https://www.linkedin.com/jobs/view/4001",
    }
    base.update(overrides)
    return base


@pytest.fixture()
def store(tmp_path):
    return Store(str(tmp_path / "t.db"))


def test_new_job_gets_sequential_id_and_needs_scoring(store):
    res = store.ingest([cand(), cand(url="https://x.com/2", role="Data Scientist")])
    assert res["new"] == ["JOB-0001", "JOB-0002"]
    assert store.get("JOB-0001")["status"] == "Needs scoring"


def test_same_linkedin_id_from_two_sources_merges(store):
    store.ingest([cand()])
    res = store.ingest([cand(source="ai-job-search", url="https://linkedin.com/jobs/view/x-4001?trk=1")])
    assert res == {"new": [], "merged": ["JOB-0001"], "blocked": [], "invalid": []}
    assert store.get("JOB-0001")["sources"] == ["career-ops", "ai-job-search"]


def test_same_source_twice_does_not_duplicate_source(store):
    store.ingest([cand()])
    store.ingest([cand()])
    assert store.get("JOB-0001")["sources"] == ["career-ops"]


def test_ats_and_linkedin_url_with_abbreviated_title_merge(store):
    store.ingest([cand(role="Sr. AI Engineer")])
    res = store.ingest([cand(source="wellfound", role="Senior AI Engineer",
                             url="https://boards.greenhouse.io/acme/jobs/77")])
    assert res["merged"] == ["JOB-0001"]
    assert len(store.all_jobs()) == 1


def test_fuzzy_title_merge_flags_possible_duplicate(store):
    store.ingest([cand(role="Senior AI Engineer - LLM Platform")])
    res = store.ingest([cand(source="himalayas", role="Senior AI Engineer, LLM Platforms",
                             url="https://himalayas.app/jobs/1", location="Dubai")])
    assert res["merged"] == ["JOB-0001"]
    assert store.get("JOB-0001")["possible_duplicate"] == 1


def test_different_seniority_is_a_different_job(store):
    store.ingest([cand(role="Senior AI Engineer")])
    res = store.ingest([cand(role="AI Engineer", url="https://x.com/9")])
    assert res["new"] == ["JOB-0002"]


def test_merge_fills_empty_fields_only(store):
    store.ingest([cand(domain="")])
    store.ingest([cand(source="ai-job-search", domain="acme.ai", location="Elsewhere")])
    job = store.get("JOB-0001")
    assert job["domain"] == "acme.ai"
    assert job["location"] == "Dubai, UAE"


def test_applied_job_reappearing_is_blocked(store):
    store.ingest([cand()])
    store.apply_user_edits([{"job_id": "JOB-0001", "status": "Applied"}])
    res = store.ingest([cand(source="gmail-alert", url="https://acme.ai/careers/ai-engineer")])
    assert res["blocked"] == ["JOB-0001"]
    assert store.get("JOB-0001")["status"] == "Applied"


def test_scores_on_ingest_set_status(store):
    store.ingest([cand(score_ai_job_search=80)])
    job = store.get("JOB-0001")
    assert job["score"] == 4.0 and job["status"] == "Queued"


@pytest.mark.parametrize(
    "scores,expected_score,expected_status",
    [
        ({"score_ai_job_search": 80}, 4.0, "Queued"),
        ({"score_ai_job_search": 79}, 3.95, "Below threshold"),
        ({"score_career_ops": 4.2, "score_ai_job_search": 70}, 4.2, "Queued"),
        ({"score_career_ops": 3.5, "score_ai_job_search": 90}, 4.5, "Queued"),
    ],
)
def test_set_scores(store, scores, expected_score, expected_status):
    store.ingest([cand()])
    store.set_scores([{"job_id": "JOB-0001", **scores}])
    job = store.get("JOB-0001")
    assert job["score"] == pytest.approx(expected_score)
    assert job["status"] == expected_status


def test_filter_fail_forces_below_threshold_and_records_reason(store):
    store.ingest([cand()])
    store.set_scores([{"job_id": "JOB-0001", "score_career_ops": 4.8,
                       "filter_fail": "No visa sponsorship"}])
    job = store.get("JOB-0001")
    assert job["status"] == "Below threshold"
    assert "No visa sponsorship" in job["gaps"]


def test_set_scores_never_touches_user_owned_status(store):
    store.ingest([cand()])
    store.apply_user_edits([{"job_id": "JOB-0001", "status": "Applied"}])
    store.set_scores([{"job_id": "JOB-0001", "score_career_ops": 2.0}])
    assert store.get("JOB-0001")["status"] == "Applied"


def test_queue_orders_by_score_and_limits(store):
    store.ingest([cand(url=f"https://x.com/{i}", role=f"Role {i}") for i in range(7)])
    store.set_scores([{"job_id": f"JOB-000{i + 1}", "score_career_ops": 4.0 + i / 10}
                      for i in range(7)])
    q = store.queue(5)
    assert [j["job_id"] for j in q] == ["JOB-0007", "JOB-0006", "JOB-0005", "JOB-0004", "JOB-0003"]


def prep(**overrides):
    base = {
        "job_id": "JOB-0001",
        "folder": "f",
        "cv_path": "f/cv.pdf",
        "cv_flag": "tailored",
        "answers_path": "f/answers.md",
        "linkedin_name": "Jane",
        "linkedin_title": "Head of AI",
        "linkedin_url": "https://linkedin.com/in/jane",
        "linkedin_note": "Hi Jane",
        "contacts": [{"name": "Bo", "title": "CTO", "email": "bo@acme.ai",
                      "email_subject": "Hi", "email_body": "Body", "credit_used": 1}],
    }
    base.update(overrides)
    return base


def test_save_prep_sets_ready_and_stores_contacts(store):
    store.ingest([cand(score_career_ops=4.5)])
    store.save_prep(prep())
    job = store.get("JOB-0001")
    assert job["status"] == "Ready to review"
    assert job["prepared_date"]
    assert store.contacts()[0]["email"] == "bo@acme.ai"
    assert store.contacts()[0]["company"] == "Acme AI"


def test_save_prep_rejects_long_note_and_too_many_contacts(store):
    store.ingest([cand(score_career_ops=4.5)])
    with pytest.raises(ValueError):
        store.save_prep(prep(linkedin_note="x" * 201))
    with pytest.raises(ValueError):
        store.save_prep(prep(contacts=[{"name": str(i)} for i in range(3)]))


def test_save_prep_unknown_job_raises(store):
    with pytest.raises(KeyError):
        store.save_prep(prep(job_id="JOB-9999"))


def test_apply_user_edits_counts_changes_and_ignores_unknown(store):
    store.ingest([cand()])
    n = store.apply_user_edits([
        {"job_id": "JOB-0001", "status": "Skipped", "notes": "too junior"},
        {"job_id": "JOB-0001", "status": "Skipped", "notes": "too junior"},
        {"job_id": "JOB-4040", "status": "Applied"},
    ])
    assert n == 1
    assert store.get("JOB-0001")["notes"] == "too junior"


def test_apply_user_edits_rejects_invalid_status(store):
    store.ingest([cand()])
    n = store.apply_user_edits([{"job_id": "JOB-0001", "status": "Whatever"}])
    assert n == 0
    assert store.get("JOB-0001")["status"] == "Needs scoring"


def test_log_run_and_runs(store):
    store.log_run({"sources": ["career-ops"], "found": 3, "new": 2, "qualified": 1,
                   "prepared": 1, "skipped": "hiring.cafe: captcha", "apollo_credits": 2})
    run = store.runs()[0]
    assert run["found"] == 3 and json.loads(run["sources"]) == ["career-ops"]


def test_seen_url_keys(store):
    store.ingest([cand()])
    assert "linkedin:4001" in store.seen_url_keys(24)


def test_ingest_reports_candidate_missing_required_fields(store):
    res = store.ingest([{"source": "x", "company": "", "role": "AI", "location": "", "url": ""}])
    assert res["new"] == [] and "company" in res["invalid"][0]["reason"]


# ---- review fixes ----
def test_fuzzy_never_merges_across_cities(store):
    store.ingest([cand(role="AI Engineer", location="Dubai")])
    res = store.ingest([cand(role="AI Engineer", location="London, UK", url="https://x.com/ldn")])
    assert res["new"] == ["JOB-0002"]


@pytest.mark.parametrize("a,b", [("AI Engineer I", "AI Engineer II"), ("ML Engineer II", "ML Engineer III"),
                                 ("Data Scientist", "Data Scientist II")])
def test_level_difference_is_a_new_job(store, a, b):
    store.ingest([cand(role=a)])
    res = store.ingest([cand(role=b, url="https://x.com/lvl")])
    assert res["new"] == ["JOB-0002"]


def test_near_title_is_new_job_flagged_possible_duplicate(store):
    store.ingest([cand(role="Machine Learning Engineer")])
    res = store.ingest([cand(role="Machine Learning Engineer, NLP", url="https://x.com/nlp")])
    assert res["new"] == ["JOB-0002"]
    assert store.get("JOB-0002")["possible_duplicate"] == 1


def test_invalid_rows_are_skipped_not_fatal(store):
    res = store.ingest([cand(company=""), cand(company=None), cand(score_career_ops="4/5", url="https://x.com/s"),
                        cand(role="Data Engineer", url="https://x.com/ok")])
    assert res["new"] == ["JOB-0001"]
    assert [i["index"] for i in res["invalid"]] == [0, 1, 2]


def test_user_cannot_set_needs_scoring(store):
    store.ingest([cand(score_career_ops=4.5)])
    assert store.apply_user_edits([{"job_id": "JOB-0001", "status": "Needs scoring"}]) == 0


# ---- found in the first live run ----
def test_merge_keeps_the_higher_score_per_scale(store):
    store.ingest([cand(score_career_ops=4.1)])
    store.ingest([cand(source="ai-job-search", url="https://linkedin.com/jobs/view/4002", score_career_ops=3.8)])
    job = store.get("JOB-0001")
    assert job["score_career_ops"] == 4.1 and job["status"] == "Queued"


def test_explicit_rescore_can_lower_a_score(store):
    store.ingest([cand(score_career_ops=4.1)])
    store.set_scores([{"job_id": "JOB-0001", "score_career_ops": 3.0}])
    assert store.get("JOB-0001")["status"] == "Below threshold"


def test_replacement_characters_are_cleaned(store):
    store.ingest([cand(role="AI Engineer � LLMs", company="Socium�")])
    job = store.get("JOB-0001")
    assert "�" not in job["role"] + job["company"]
    assert job["role"] == "AI Engineer - LLMs"
