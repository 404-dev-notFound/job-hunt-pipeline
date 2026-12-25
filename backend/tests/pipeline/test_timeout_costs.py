"""A request that always times out is bounded in sends and in money, with the REAL router, spender, ledger, budget guard and
Anthropic adapter (only the HTTP transport is a fake): one send per call (a timed-out request is never repeated), a booked
worst-case estimate per timed-out send, MAX_FAILED_ATTEMPTS counted attempts per job, then it is parked with a note."""
import json
from pathlib import Path

import httpx2
from sqlalchemy import func, insert, select

from contracts import tables
from contracts.models import NormalizedPosting, Profile
from jhp.domain.ingest import SqlIngestService
from jhp.llm.breaker import CircuitBreaker
from jhp.llm.budget import BudgetGuard
from jhp.llm.ledger import CacheStore, UsageLedger
from jhp.llm.prompts import PromptLibrary
from jhp.llm.providers.anthropic import AnthropicProvider
from jhp.llm.router import Router
from jhp.pipeline.reads import MAX_FAILED_ATTEMPTS, SqlPipelineReads
from jhp.scoring.service import SqlScorer
from jhp.wiring import LibraryPrompts, LlmBudget
from tests.domain.fakes import FakeJobsRepo
from tests.llm.helpers import GOOD_TRIAGE, FakeSecrets, FakeSettings, anthropic_message, no_sleep
from tests.pipeline.harness import make_harness

BASE = json.loads((Path(__file__).resolve().parents[2] / "contracts" / "fixtures" / "normalized_posting.json").read_text("utf-8"))


def build(engine, clock, tmp_path, jobs, caps=None):
    sent = {"triage": 0, "evaluate": 0}
    seen = []

    def handle(request):
        body = json.loads(request.content)
        if "haiku" in body["model"]:
            sent["triage"] += 1
            return httpx2.Response(200, json=anthropic_message(json.dumps(GOOD_TRIAGE)))
        sent["evaluate"] += 1
        seen.append(body)
        raise httpx2.ReadTimeout("slow", request=request)

    settings = FakeSettings({"provider": "anthropic", "status": "ok", **({"caps": caps} if caps else {})})
    ledger = UsageLedger(engine, clock)
    secrets = FakeSecrets({"ai:anthropic": "sk-ant-x"})

    def factory(_provider, models):
        return AnthropicProvider(models=models, secrets=secrets, sleep=no_sleep, transport=httpx2.MockTransport(handle))

    router = Router(settings=settings, factory=factory, ledger=ledger, cache=CacheStore(engine, clock), guard=BudgetGuard(ledger),
                    breaker=CircuitBreaker(settings, clock, secrets), clock=clock)
    profile = Profile(target_titles=["machine learning engineer"], target_locations=["Dubai"], languages=["English (C1)"])
    repo = FakeJobsRepo(engine)
    h = make_harness(engine, clock, tmp_path, max_prepare_per_run=0)
    h.svc.scorer = SqlScorer(engine, router, repo, lambda: profile, clock, prompts=LibraryPrompts(PromptLibrary()))
    h.svc.ingest = SqlIngestService(engine, repo, lambda: profile, clock)
    h.svc.budget = LlmBudget(engine, ledger, settings)
    for i in range(jobs):
        h.inbox.add(NormalizedPosting.model_validate({**BASE, "company": f"Example{i} Corp", "title": "Machine Learning Engineer",
                                                     "url": f"https://jobs{i}.example.com/p/{i}", "apply_url": None,
                                                     "listing_identity": None, "requisition_id": None}))
    return h, sent, ledger, seen


def run(h, clock, hours):
    clock.advance(hours=hours)
    h.execute(h.new_run())


def evaluate_ledger(engine):
    with engine.connect() as conn:
        return conn.execute(select(func.count(), func.coalesce(func.sum(tables.ai_usage.c.est_cost_usd), 0.0))
                            .where(tables.ai_usage.c.tier == "score")).one()


def test_a_timed_out_call_is_sent_once_and_booked_at_a_worst_case_estimate(engine, clock, tmp_path):
    h, sent, ledger, seen = build(engine, clock, tmp_path, 1)
    run(h, clock, 1)
    assert sent["evaluate"] == 1  # no retry of a request that may already have been generated (was 3 sends)
    rows, booked = evaluate_ledger(engine)
    assert rows == 1 and booked > 0.01  # one send's worst case: the old behaviour booked nothing at all
    assert ledger.month()[0] >= booked


def test_a_job_that_always_times_out_costs_a_fixed_number_of_sends_in_total_not_per_day_forever(engine, clock, tmp_path):
    h, sent, ledger, seen = build(engine, clock, tmp_path, 1)
    for _ in range(40):  # ten days of four slots
        run(h, clock, 6)
    assert sent["evaluate"] == MAX_FAILED_ATTEMPTS == 6
    rows, booked = evaluate_ledger(engine)
    assert rows == 6 and booked < 1.2  # counted by the ledger, a few cents each, bounded
    with engine.connect() as conn:
        assert conn.execute(select(tables.jobs.c.status)).scalar() == "Below threshold"  # parked, not deleted
        notes = conn.execute(select(tables.status_events.c.note)).scalars().all()
    assert notes == [] or "no answer in time (6 of 6 attempts)" in notes[-1]  # the test repo records no events


def test_ten_jobs_that_time_out_are_bounded_too(engine, clock, tmp_path):
    h, sent, ledger, seen = build(engine, clock, tmp_path, 10)
    for _ in range(40):
        run(h, clock, 6)
    assert sent["evaluate"] <= 10 * MAX_FAILED_ATTEMPTS


def test_the_daily_cap_sees_the_timeouts_and_stops_the_spending(engine, clock, tmp_path):
    from contracts.models import Caps
    cap = Caps(usd_per_run=1.0, usd_per_day=0.3, usd_per_month=10.0, tokens_per_run=1_000_000, tokens_per_day=10_000_000)
    h, sent, ledger, seen = build(engine, clock, tmp_path, 10, caps=cap.model_dump())
    run(h, clock, 1)
    assert 1 <= sent["evaluate"] < 10  # the cap stopped the run: timeouts were booked, so the day's spend rose to it
    assert 0 < ledger.today()[0] <= cap.usd_per_day


def test_a_timeout_is_a_counted_failure_but_a_429_is_not(engine, clock):
    reads = SqlPipelineReads(engine)
    with engine.begin() as conn:
        conn.execute(insert(tables.jobs).values(job_id="J-0001", status="Queued", created_at="2026-12-24T06:00:00Z"))
        for n, code in enumerate(["timeout", "rate_limited", *["timeout"] * 5], start=1):
            conn.execute(insert(tables.runs).values(id=n, trigger="manual", status="succeeded", started_at="2026-12-24T06:00:00Z"))
            conn.execute(insert(tables.run_steps).values(run_id=n, name="evaluate", job_id="J-0001", status="failed", error_code=code,
                                                        finished_at="2026-12-20T06:00:0%dZ" % n, kind="job"))
    assert reads.jobs_needing_evaluation(5, clock.now()) == []  # six counted timeouts (the 429 ignored)


def test_a_step_left_running_by_a_crashed_run_counts_once_the_run_is_over(engine, clock):
    reads = SqlPipelineReads(engine)
    with engine.begin() as conn:
        conn.execute(insert(tables.jobs).values(job_id="J-0001", status="Queued", created_at="2026-12-24T06:00:00Z"))
        for run_id in range(1, MAX_FAILED_ATTEMPTS + 1):
            conn.execute(insert(tables.runs).values(id=run_id, trigger="manual", status="partial", started_at="2026-12-01T06:00:00Z"))
            conn.execute(insert(tables.run_steps).values(run_id=run_id, name="evaluate", job_id="J-0001", status="running",
                                                        started_at="2026-12-01T06:00:00Z", kind="job"))
    assert reads.jobs_needing_evaluation(5, clock.now()) == []
    with engine.begin() as conn:  # a run still in progress does not count: its step is simply being worked on
        conn.execute(tables.runs.update().values(status="running"))
    assert reads.jobs_needing_evaluation(5, clock.now()) == ["J-0001"]


def test_dead_jobs_do_not_fill_the_window_of_fresh_ones(engine, clock):
    reads = SqlPipelineReads(engine)
    with engine.begin() as conn:
        for run_id in (1, 2, 3):
            conn.execute(insert(tables.runs).values(id=run_id, trigger="manual", status="succeeded", started_at="2026-12-20T06:00:00Z"))
        for n in range(1, 27):  # 26 exhausted jobs, older than the fresh one
            job = f"J-{n:04d}"
            conn.execute(insert(tables.jobs).values(job_id=job, status="Queued", created_at=f"2026-12-01T06:00:{n:02d}Z"))
            for run_id in (1, 2, 3):
                conn.execute(insert(tables.run_steps).values(run_id=run_id, name="evaluate", job_id=job, status="failed", kind="job",
                                                            error_code="bad_output", finished_at="2026-12-20T06:00:00Z"))
        conn.execute(insert(tables.jobs).values(job_id="J-9999", status="Queued", created_at="2026-12-23T06:00:00Z"))
    assert reads.jobs_needing_evaluation(5, clock.now()) == ["J-9999"]
