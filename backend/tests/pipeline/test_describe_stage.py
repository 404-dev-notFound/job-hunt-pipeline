"""The describe step with the REAL ingest service, scorer, jobs repo and reads: a posting listed without its text is read
before it is scored, is never evaluated without a text, and jobs an earlier version threw away on empty text come back."""
import json
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from sqlalchemy import insert, select, update

from contracts import tables
from contracts.models import NormalizedPosting, Profile
from jhp.db.jobs_repo import SqlJobsRepo
from jhp.domain.ingest import SqlIngestService
from jhp.integrations.paste import posting_from_text
from jhp.llm.prompts import PromptLibrary
from jhp.pipeline import describe_stage
from jhp.scoring.service import SqlScorer
from jhp.sources.describe import PostingDescriber
from jhp.sources.scanner_client import ScannerError
from jhp.wiring import LibraryPrompts
from tests.description_texts import ML_TEXT
from tests.pipeline.harness import make_harness
from tests.scoring.conftest import FakeRouter, seed_facts
from tests.sources.test_describe import BLANK, FakeScanner

TRIAGE, EVALUATION = "contracts.models.TriageOutput", "contracts.models.Evaluation"
ROLE = "Machine Learning Engineer"


@pytest.fixture
def world(engine, clock, tmp_path):
    seed_facts(engine)
    profile = Profile(target_titles=[ROLE], target_locations=["Dubai"], languages=["English (C1)"])
    router, repo, scanner = FakeRouter(), SqlJobsRepo(engine, clock.now), FakeScanner()
    h = make_harness(engine, clock, tmp_path, max_prepare_per_run=0)
    h.svc.jobs = repo
    h.svc.scorer = SqlScorer(engine, router, repo, lambda: profile, clock, prompts=LibraryPrompts(PromptLibrary()))
    h.svc.ingest = SqlIngestService(engine, repo, lambda: profile, clock)
    h.svc.describer = PostingDescriber(engine, scanner, h.svc.ingest, sleep=lambda _s: None)
    return SimpleNamespace(h=h, engine=engine, clock=clock, router=router, scanner=scanner, ingest=h.svc.ingest)


def list_job(world, n=1, host="jobs.example.com", text=""):
    return world.ingest.ingest(NormalizedPosting(origin="scanner", source_id=1, source_label="x", title=ROLE, company=f"Acme {n}",
                                                 url=f"https://{host}/job/{n}", location="Dubai", description_text=text, **BLANK)).job_id


def run(world, hours=1):
    world.clock.advance(hours=hours)
    started = world.h.new_run()
    status = world.h.execute(started)
    return SimpleNamespace(status=status, **{k: getattr(world.h.store.get_run(started.id), k) for k in ("counts", "notes")}, id=started.id)


def job(world, job_id="J-0001"):
    with world.engine.connect() as conn:
        return conn.execute(select(tables.jobs).where(tables.jobs.c.job_id == job_id)).one()


def calls(world, model):
    return [r for r in world.router.requests if r.output_model == model]


def scorers(world, job_id="J-0001"):
    s = tables.job_scores
    with world.engine.connect() as conn:
        return conn.execute(select(s.c.scorer).where(s.c.job_id == job_id).order_by(s.c.id)).scalars().all()


def refuse(world, code, n=1):
    world.scanner.answers[f"https://jobs.example.com/job/{n}"] = ScannerError("refused", code)


def test_the_text_is_read_before_the_first_model_call(world):
    list_job(world)
    done = run(world)
    assert done.status == "succeeded" and done.counts["described"] == 1
    assert "ranking models" in calls(world, TRIAGE)[0].untrusted_text and "ranking models" in calls(world, EVALUATION)[0].untrusted_text
    assert "descriptions: 1 read, 0 not available" in done.notes
    assert scorers(world) == ["triage", "evaluate"]


def test_a_posting_with_its_text_is_not_fetched(world):
    list_job(world, text=ML_TEXT)
    run(world)
    assert world.scanner.calls == [] and scorers(world) == ["triage", "evaluate"]


def test_small_batches_give_a_waiting_evaluation_the_first_reservation(world):
    world.h.svc.budget.triage_batch_size = lambda: 3
    for n in range(1, 6):
        list_job(world, n, text=ML_TEXT)
    world.h.svc.jobs.set_status("J-0001", "Queued", "system", "waiting for evaluation")
    run(world)
    assert calls(world, TRIAGE) == [] and len(calls(world, EVALUATION)) == 1
    run(world)
    assert len(calls(world, TRIAGE)) == 3


def test_an_unreadable_posting_is_never_evaluated_or_discarded_and_says_why(world):
    list_job(world)
    refuse(world, "robots_disallowed")
    done = run(world)
    assert done.status == "succeeded"  # a page we may not read is not a failure of the run
    row = job(world)
    assert row.status == "Needs scoring" and row.score_5 == 0
    assert row.fit_summary.startswith("Needs description: the site does not allow automated reading")
    assert world.router.requests == [] and scorers(world) == []
    assert "1 not available (the site does not allow automated reading: 1)" in done.notes
    with world.engine.connect() as conn:
        assert conn.execute(select(tables.job_scores.c.confidence)).scalars().all() == []


def test_a_triage_that_says_no_on_the_title_alone_does_not_discard_the_job(world):
    list_job(world)
    refuse(world, "upstream_timeout")
    world.router.answers[TRIAGE] = {"archetype_fit": 1, "comp_fit": None, "location_fit": 1, "cv_match": 1, "soft_flags": [], "hard_dq": None, "reason": "Too vague."}
    run(world)
    assert job(world).status == "Needs scoring" and job(world).fit_summary.startswith("Needs description")


def test_retries_wait_longer_each_time_stop_after_five_and_cost_no_model_calls(world):
    list_job(world)
    refuse(world, "upstream_timeout")
    run(world)
    run(world, hours=1)
    assert len(world.scanner.calls) == 1  # too early
    run(world, hours=2)
    assert len(world.scanner.calls) == 2
    run(world, hours=4)
    assert len(world.scanner.calls) == 2  # the second wait is longer
    for _ in range(12):
        run(world, hours=48)
    assert len(world.scanner.calls) == 5
    assert calls(world, TRIAGE) == [] and calls(world, EVALUATION) == []


def test_a_page_that_becomes_readable_is_scored_then(world):
    list_job(world)
    refuse(world, "upstream_timeout")
    run(world)
    world.scanner.answers.clear()
    run(world, hours=4)
    assert scorers(world) == ["triage", "evaluate"]
    assert not job(world).fit_summary.startswith("Needs description")


def test_pasted_text_gets_the_job_scored_in_the_next_run(world):
    job_id = list_job(world)
    refuse(world, "robots_disallowed")
    run(world)
    world.h.inbox.add(posting_from_text(f"Title: {ROLE}\nCompany: Acme 1\nhttps://jobs.example.com/job/1\n\n{ML_TEXT}"))
    run(world)
    assert len(world.scanner.calls) == 1 and scorers(world, job_id) == ["triage", "evaluate"]


def test_when_the_scanner_is_down_the_jobs_wait_and_nothing_is_counted_against_them(world):
    for n in (1, 2, 3):
        list_job(world, n)
        world.scanner.answers[f"https://jobs.example.com/job/{n}"] = ScannerError("scanner unreachable (ConnectError)")
    for _ in range(7):
        done = run(world)
    assert len(world.scanner.calls) == 7  # one try per run, not one per job
    assert done.status == "succeeded" and "the scanner did not answer" in done.notes and world.router.requests == []
    world.scanner.answers.clear()
    run(world)
    assert len(calls(world, EVALUATION)) == 3


def test_one_host_gets_at_most_fifteen_requests_per_run_and_the_rest_waits_for_its_text(world, monkeypatch):
    for n in range(1, 21):
        list_job(world, n)
    other = list_job(world, 99, host="careers.example.org")
    world.h.profile.profile = Profile(max_score_per_run=50, max_prepare_per_run=0)
    run(world)
    assert [urlsplit(u).hostname for u in world.scanner.calls].count("jobs.example.com") == describe_stage.MAX_PER_HOST
    assert scorers(world, other) == ["triage", "evaluate"]  # another host is not held up
    assert all("ranking models" in r.untrusted_text for r in world.router.requests) and len(calls(world, TRIAGE)) == 16
    run(world)
    assert len(calls(world, EVALUATION)) == 21


def test_the_step_stops_at_its_time_limit(world):
    for n in (1, 2, 3):
        list_job(world, n)
    fetch = world.scanner.fetch_posting

    def slow(url):
        world.clock.advance(minutes=4)
        return fetch(url)

    world.scanner.fetch_posting = slow
    done = run(world)
    assert len(world.scanner.calls) == 2 and "time limit reached" in done.notes


# ---- jobs scored without a text by an earlier version ---------------------------------------------------------------------

def scored_on_nothing(world, n=1, status="Below threshold"):
    """What the first version left behind: triaged and evaluated on an empty description."""
    job_id = list_job(world, n)
    with world.engine.begin() as conn:
        run_id = conn.execute(insert(tables.runs).values(trigger="manual", status="succeeded", dry_run=0, counts="{}", skipped="[]")).inserted_primary_key[0]
        for name, score in (("triage", 4.8), ("evaluate", 0.8)):
            conn.execute(insert(tables.run_steps).values(run_id=run_id, name=name, kind="job", job_id=job_id, status="succeeded", attempts=1))
            conn.execute(insert(tables.job_scores).values(job_id=job_id, scorer=name, fit_100=int(score * 20), score_5=score, band="skip",
                                                          verdict="Skip", confidence="low", triage_5=score if name == "triage" else None, created_at="2026-12-25T10:20:00Z"))
        conn.execute(update(tables.jobs).where(tables.jobs.c.job_id == job_id).values(status=status, score_5=0.8, fit_summary="Matches target role."))
    return job_id


def test_jobs_discarded_on_an_empty_description_are_read_and_scored_once(world):
    job_id = scored_on_nothing(world)
    done = run(world)
    assert scorers(world, job_id) == ["triage", "evaluate", "triage", "evaluate"]
    assert "1 job(s) had been scored without a description" in done.notes
    assert "ranking models" in calls(world, EVALUATION)[0].untrusted_text
    again = run(world, hours=48)
    assert len(world.router.requests) == 2 and "had been scored" not in (again.notes or "")
    with world.engine.connect() as conn:
        assert len(conn.execute(select(tables.jobs.c.job_id)).all()) == 1


def test_a_discarded_job_whose_page_cannot_be_read_becomes_visible_without_new_model_calls(world):
    job_id = scored_on_nothing(world)
    refuse(world, "upstream_http_404")
    run(world)
    row = job(world, job_id)
    assert (row.status, row.score_5) == ("Needs scoring", 4.8) and "the posting page is gone" in row.fit_summary
    assert world.router.requests == []


def test_a_rescored_job_that_missed_its_evaluation_gets_it_in_a_later_run(world):
    """The old successful evaluate step must not count as the evaluation of the new text."""
    job_id = scored_on_nothing(world)
    good = world.router.answers[EVALUATION]

    def fail(_request):
        from contracts.ports import LLMError
        raise LLMError("bad_output", "x")

    world.router.answers[EVALUATION] = fail
    run(world)
    assert job(world, job_id).status == "Queued"
    world.router.answers[EVALUATION] = good
    run(world, hours=3)
    assert scorers(world, job_id)[-1] == "evaluate" and len(calls(world, EVALUATION)) == 2


def test_only_jobs_judged_on_nothing_are_taken_back(world):
    applied, filtered, described = scored_on_nothing(world, 1, "Applied"), list_job(world, 2), list_job(world, 3, text=ML_TEXT)
    with world.engine.begin() as conn:
        conn.execute(update(tables.jobs).where(tables.jobs.c.job_id.in_((filtered, described))).values(status="Below threshold"))
    assert world.h.svc.reads.jobs_scored_without_description(10) == []
    run(world)
    assert [job(world, j).status for j in (applied, filtered, described)] == ["Applied", "Below threshold", "Below threshold"]


@pytest.mark.anyio
async def test_the_scorer_refuses_to_evaluate_without_a_text_whoever_asks(world):
    from jhp.domain.description import DescriptionMissing
    job_id = list_job(world)
    with pytest.raises(DescriptionMissing):
        await world.h.svc.scorer.triage(job_id)
    with pytest.raises(DescriptionMissing):
        await world.h.svc.scorer.evaluate(job_id)
    assert world.router.requests == [] and job(world, job_id).fit_summary.startswith("Needs description")


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_a_queued_job_without_a_text_is_held_even_without_a_describer(world):
    world.h.svc.describer = None
    job_id = scored_on_nothing(world, status="Queued")
    run(world)
    assert job(world, job_id).status == "Needs scoring" and calls(world, EVALUATION) == []


def test_the_reason_is_stored_on_the_posting(world):
    list_job(world)
    refuse(world, "robots_unreadable")
    run(world)
    with world.engine.connect() as conn:
        report = json.loads(conn.execute(select(tables.postings.c.guard_report)).scalar())
    assert report["description"] == {"status": "unavailable", "reason": "robots_unreadable"}
