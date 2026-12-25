"""A prepared job whose new score says Skip leaves "Ready to review", unless the user has touched it."""
import json

import pytest
from contracts import tables
from jhp.db.jobs_repo import SqlJobsRepo
from jhp.scoring.service import SqlScorer
from sqlalchemy import insert, select, update

from tests.description_texts import long_enough
from tests.scoring.conftest import FixedClock
from tests.scoring.test_hard_gates import LEAD, lying

pytestmark = pytest.mark.anyio
AT = "2026-12-09T10:00:00Z"


@pytest.fixture
def prepared(engine, router, profile, ingest_job, make_eval):
    """A job prepared by the pipeline with one document; its posting asks for 10-12 years and a master's degree."""
    job = ingest_job(description_text=LEAD)
    router.answers["contracts.models.Evaluation"] = lying(make_eval).model_dump(mode="json")
    with engine.begin() as conn:
        conn.execute(update(tables.jobs).values(status="Ready to review", updated_by="system", prepared_at=AT, folder="f", cv_flag="tailored"))
        conn.execute(insert(tables.documents).values(job_id=job, kind="tailored_pdf", path="f/cv.pdf", created_at=AT))
    return job, SqlScorer(engine, router, SqlJobsRepo(engine, FixedClock().now), lambda: profile, FixedClock())


def state(engine, job):
    with engine.connect() as conn:
        row = conn.execute(select(tables.jobs).where(tables.jobs.c.job_id == job)).one()
        notes = conn.execute(select(tables.status_events.c.note, tables.status_events.c.source).where(
            tables.status_events.c.job_id == job, tables.status_events.c.to_status == "Below threshold")).all()
        documents = conn.execute(select(tables.documents.c.path)).scalars().all()
    return row, notes, documents


async def test_a_prepared_job_that_is_now_a_skip_is_demoted_with_the_reason_and_keeps_its_documents(prepared, engine):
    job, scorer = prepared
    assert (await scorer.evaluate(job)).verdict == "Skip (gate)"
    row, [(note, source)], documents = state(engine, job)
    assert row.status == "Below threshold" and row.score_5 == 2.5 and source == "system"
    assert note.startswith("Re-scored under the new rules: the posting asks for 10+ years") and "master's degree" in note and len(note) <= 500
    assert documents == ["f/cv.pdf"] and (row.prepared_at, row.folder, row.cv_flag) == (AT, "f", "tailored")


@pytest.mark.parametrize("touched", [
    {"applied_at": AT}, {"emailed_at": AT}, {"linkedin_at": AT}, {"reviewed_at": AT}, {"notes": "Call them"}, {"follow_up_due": "2026-12-20"},
    {"updated_by": "user"}])
async def test_a_job_the_user_touched_stays_where_it_is(prepared, engine, touched):
    job, scorer = prepared
    with engine.begin() as conn:
        conn.execute(update(tables.jobs).values(**touched))
    await scorer.evaluate(job)
    row, notes, _ = state(engine, job)
    assert row.status == "Ready to review" and notes == [] and row.score_5 == 2.5  # the new score is shown all the same


@pytest.mark.parametrize("trace", ["contact", "cv_decision", "status_event"])
async def test_work_the_user_did_next_to_the_job_counts_as_touched(prepared, engine, trace):
    job, scorer = prepared
    row = {"contact": insert(tables.contacts).values(job_id=job, name="Sam Example", source="manual", created_at=AT),
           "cv_decision": insert(tables.cv_decisions).values(job_id=job, slot_id="s", decision="accepted", decided_at=AT),
           "status_event": insert(tables.status_events).values(job_id=job, from_status="Skipped", to_status="Ready to review", source="user", at=AT)}[trace]
    with engine.begin() as conn:
        conn.execute(row)
    await scorer.evaluate(job)
    assert state(engine, job)[0].status == "Ready to review"


async def test_a_prepared_job_that_is_not_a_skip_stays(prepared, engine, router, make_eval):
    job, scorer = prepared
    with engine.begin() as conn:
        conn.execute(update(tables.postings).values(description_text=long_enough(LEAD.replace("10\u201312", "2").replace(
            "Ph.D. or M.Sc.", "BSc").replace("at least 3 years leading R&D teams", "a friendly team"))))
    answer = json.loads(json.dumps(router.answers["contracts.models.Evaluation"]))
    answer["requirements"] = []
    for dim in answer["dimensions"]:
        dim["score_0_100"] = 70
    router.answers["contracts.models.Evaluation"] = answer
    assert (await scorer.evaluate(job)).verdict == "Consider"
    assert state(engine, job)[0].status == "Ready to review"


async def test_the_reason_without_a_failed_check_is_the_cap_or_the_score(prepared, engine, router):
    job, scorer = prepared
    with engine.begin() as conn:
        conn.execute(update(tables.postings).values(description_text=LEAD.split("Qualifications")[0] + "Kubernetes in production is part of the daily work here. " * 6))
    answer = json.loads(json.dumps(router.answers["contracts.models.Evaluation"]))
    answer["requirements"] = [{"requirement": "Kubernetes", "jd_quote": "Kubernetes in production", "importance": "critical",
                               "evidence_tier": "stated", "match": "no", "fact_ids": []}]
    router.answers["contracts.models.Evaluation"] = answer
    assert (await scorer.evaluate(job)).verdict == "Skip"
    assert state(engine, job)[1][0].note == "Re-scored under the new rules: a critical requirement is not met: Kubernetes"
