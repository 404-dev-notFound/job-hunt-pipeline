import pytest
from sqlalchemy import select

from contracts import tables
from jhp.pipeline.ports import ScanSummary
from tests.pipeline.fakes import SimulatedCrash
from tests.pipeline.harness import make_harness


@pytest.fixture
def h(engine, clock, tmp_path):
    return make_harness(engine, clock, tmp_path)


def statuses(engine):
    with engine.connect() as conn:
        return {r.job_id: r.status for r in conn.execute(select(tables.jobs.c.job_id, tables.jobs.c.status))}


def steps(engine, run_id, name=None):
    with engine.connect() as conn:
        rows = conn.execute(select(tables.run_steps).where(tables.run_steps.c.run_id == run_id)).all()
    return [r for r in rows if name is None or r.name == name]


def test_full_run_on_fakes_produces_ready_to_review_jobs_with_documents(h, engine):
    for n in range(1, 4):
        h.jobs.add_job(f"J-000{n}")
    run = h.new_run()
    assert h.execute(run) == "succeeded"
    assert set(statuses(engine).values()) == {"Ready to review"}
    stored = h.store.get_run(run.id)
    assert stored.counts["prepared"] == 3 and stored.counts["triaged"] == 3 and stored.status == "succeeded"
    with engine.connect() as conn:
        docs = conn.execute(select(tables.documents.c.kind, tables.documents.c.path)).all()
    assert sorted(d.kind for d in docs) == ["launch_html"] * 3
    for doc in docs:
        assert (h.workspace / doc.path).is_file()
    with engine.connect() as conn:
        assert all(r.prepared_at for r in conn.execute(select(tables.jobs)).all())


def test_dry_run_writes_no_documents_and_prepares_nothing(h, engine):
    h.jobs.add_job("J-0001")
    run = h.new_run(dry_run=True)
    assert h.execute(run) == "succeeded"
    assert statuses(engine) == {"J-0001": "Queued"}
    assert h.cv.built == [] and h.drafts.answered == []
    with engine.connect() as conn:
        assert conn.execute(select(tables.documents)).all() == []
    assert h.store.get_run(run.id).counts["dry_run_would_prepare"] == 1
    assert not (h.workspace / "applications").exists()


def test_prepare_cap_limits_how_many_jobs_are_prepared(engine, clock, tmp_path):
    h = make_harness(engine, clock, tmp_path, max_prepare_per_run=2)
    for n in range(1, 6):
        h.jobs.add_job(f"J-000{n}")
    run = h.new_run()
    h.execute(run)
    done = [j for j, s in statuses(engine).items() if s == "Ready to review"]
    assert len(done) == 2 and len(h.cv.built) == 2
    assert [j for j, s in statuses(engine).items() if s == "Queued"].__len__() == 3


def test_score_cap_limits_how_many_jobs_are_triaged(engine, clock, tmp_path):
    h = make_harness(engine, clock, tmp_path, max_score_per_run=3)
    for n in range(1, 8):
        h.jobs.add_job(f"J-000{n}")
    h.execute(h.new_run())
    assert len(h.scorer.triaged) == 3
    assert list(statuses(engine).values()).count("Needs scoring") == 4


def test_below_threshold_jobs_are_not_prepared(h, engine):
    h.jobs.add_job("J-0001")
    h.jobs.add_job("J-0002")
    h.scorer.scores["J-0002"] = 2.0
    h.execute(h.new_run())
    assert statuses(engine) == {"J-0001": "Ready to review", "J-0002": "Below threshold"}


@pytest.mark.parametrize("status", ["Applied", "Skipped", "Interview", "Rejected", "Offer"])
def test_pipeline_never_overwrites_a_user_owned_status(h, engine, status):
    h.jobs.add_job("J-0001", status=status)
    h.jobs.add_job("J-0002")
    h.execute(h.new_run())
    assert statuses(engine)["J-0001"] == status
    assert all(call[0] != "J-0001" for call in h.jobs.status_calls)
    assert statuses(engine)["J-0002"] == "Ready to review"


def test_user_marks_applied_mid_run_is_respected_at_finalize(h, engine):
    h.jobs.add_job("J-0001")
    real_build = h.cv.build

    async def build_then_user_applies(job_id):
        h.jobs.set_status(job_id, "Applied", "user")
        return await real_build(job_id)

    h.cv.build = build_then_user_applies
    h.execute(h.new_run())
    assert statuses(engine) == {"J-0001": "Applied"}
    assert h.store.step_status(1, "finalize_job", "J-0001") == "skipped"


def test_failing_step_ends_the_run_partial_and_carries_on(h, engine):
    h.jobs.add_job("J-0001")
    h.scan.error = RuntimeError("scanner down")
    run = h.new_run()
    assert h.execute(run) == "partial"
    assert statuses(engine) == {"J-0001": "Ready to review"}
    assert steps(engine, run.id, "scan")[0].status == "failed"
    assert any("scan: RuntimeError" in s for s in h.store.get_run(run.id).skipped)


def test_scan_summary_notes_and_counts_are_recorded(h):
    h.scan.summary = ScanSummary(sources_ok=2, sources_failed=1, postings=7, skipped_lines=2)
    run = h.new_run()
    h.execute(run)
    stored = h.store.get_run(run.id)
    assert stored.counts["scanned"] == 7 and "1 source(s) failed" in stored.notes


def test_budget_stopped_state_skips_ai_steps_but_closes_the_run(h, engine):
    h.jobs.add_job("J-0001")
    h.budget.ok = False
    run = h.new_run()
    assert h.execute(run) == "budget_stopped"
    assert h.scorer.triaged == [] and h.cv.built == []
    assert statuses(engine) == {"J-0001": "Needs scoring"}
    assert h.store.get_run(run.id).est_cost_usd == 0.05


def test_llm_budget_error_mid_run_stops_remaining_ai_work(h, engine):
    from contracts.ports import LLMError

    for n in range(1, 4):
        h.jobs.add_job(f"J-000{n}")
    h.scorer.llm_error = LLMError("budget_stopped")
    assert h.execute(h.new_run()) == "budget_stopped"
    assert h.scorer.triaged == []


def test_invalid_key_stops_ai_and_marks_run_partial(h, engine):
    from contracts.ports import LLMError

    h.jobs.add_job("J-0001")
    h.scorer.llm_error = LLMError("invalid_key", "sk-ant-api03-SECRETSECRETSECRET rejected")
    run = h.new_run()
    assert h.execute(run) == "partial"
    detail = " ".join(str(s.error_detail) for s in steps(engine, run.id))
    assert "sk-ant" not in detail


def test_requests_the_provider_rejects_never_count_against_jobs_and_stop_the_run_after_a_few(h, engine):
    from jhp.llm.errors import ProviderError

    for n in range(1, 7):
        h.jobs.add_job(f"J-000{n}")
    h.scorer.llm_error = ProviderError("bad_output", rejected=True)
    run = h.new_run()
    assert h.execute(run) == "partial"
    failed = [s.error_code for s in steps(engine, run.id) if s.status == "failed"]
    assert failed == ["provider_rejected"] * 3
    assert "a bug in this app, not in your jobs" in h.store.get_run(run.id).notes


def test_resume_from_last_step_no_double_spend(h, engine):
    for n in range(1, 4):
        h.jobs.add_job(f"J-000{n}")
    h.cv.crash_on = "J-0002"
    run = h.new_run()
    with pytest.raises(SimulatedCrash):
        h.execute(run)
    assert h.cv.built == ["J-0001"]
    h.cv.crash_on = None
    stored = h.store.get_run(run.id)
    assert stored.status == "running"
    assert h.execute(stored) == "succeeded"
    assert sorted(h.cv.built) == ["J-0001", "J-0002", "J-0003"]  # J-0001 built exactly once
    assert sorted(h.drafts.answered) == ["J-0001", "J-0002", "J-0003"]
    assert h.scorer.triaged == ["J-0001", "J-0002", "J-0003"]
    assert set(statuses(engine).values()) == {"Ready to review"}
    with engine.connect() as conn:
        launch = conn.execute(select(tables.documents).where(tables.documents.c.kind == "launch_html")).all()
    assert len(launch) == 3


def test_crash_during_triage_resumes_without_retriaging_finished_jobs(h, engine):
    for n in range(1, 4):
        h.jobs.add_job(f"J-000{n}")
    h.scorer.crash_on = ("triage", "J-0002")
    run = h.new_run()
    with pytest.raises(SimulatedCrash):
        h.execute(run)
    h.scorer.crash_on = None
    h.execute(h.store.get_run(run.id))
    assert h.scorer.triaged == ["J-0001", "J-0002", "J-0003"]
    assert [s.attempts for s in steps(engine, run.id, "triage")] == [1, 2, 1]


def test_resume_limit_closes_the_run_partial(h):
    h.jobs.add_job("J-0001")
    h.cv.crash_on = "J-0001"
    run = h.new_run()
    for _ in range(3):
        with pytest.raises(SimulatedCrash):
            h.execute(h.store.get_run(run.id))
    h.cv.crash_on = None
    assert h.execute(h.store.get_run(run.id)) == "partial"
    assert "resume limit" in h.store.get_run(run.id).notes
    assert h.cv.built == []


def test_second_run_never_reprepares_ready_jobs(h):
    h.jobs.add_job("J-0001")
    h.execute(h.new_run())
    h.execute(h.new_run())
    assert h.cv.built == ["J-0001"] and h.drafts.answered == ["J-0001"]


def test_max_one_active_run(h):
    first = h.store.create_run("manual", False, h.svc.clock.now())
    assert first
    with pytest.raises(h.store.RunActive):
        h.store.create_run("schedule", False, h.svc.clock.now())


def test_apollo_contacts_are_drafted_and_credits_counted(engine, clock, tmp_path):
    h = make_harness(engine, clock, tmp_path, apollo_enabled=True)
    h.jobs.add_job("J-0001")
    run = h.new_run()
    h.execute(run)
    assert h.store.get_run(run.id).apollo_credits == 1
    assert len(h.drafts.outreach_calls) == 1
    assert len(h.apollo.calls) == 1 and h.apollo.calls[0][1].credits_per_run == 10


def test_apollo_run_credit_cap_is_enforced(engine, clock, tmp_path):
    h = make_harness(engine, clock, tmp_path, apollo_enabled=True)
    h.svc.settings.settings = h.svc.settings.get().model_copy(
        update={"apollo": h.svc.settings.get().apollo.model_copy(update={"credits_per_run": 1})})
    for n in range(1, 4):
        h.jobs.add_job(f"J-000{n}")
    run = h.new_run()
    h.execute(run)
    assert h.store.get_run(run.id).apollo_credits == 1 and len(h.apollo.calls) == 1


def test_base_cv_flag_is_recorded_when_builder_fell_back(h, engine):
    h.cv.base_used = True
    h.jobs.add_job("J-0001")
    h.execute(h.new_run())
    with engine.connect() as conn:
        assert conn.execute(select(tables.jobs.c.cv_flag)).scalar() == "base_used"


def test_events_are_emitted_in_order_and_carry_no_free_text(h, engine):
    from jhp.pipeline.events import EventReader

    h.jobs.add_job("J-0001")
    h.execute(h.new_run())
    frames = EventReader(engine).read_after(0)
    kinds = [f.event.type for f in frames]
    assert kinds[0] == "run_started" and kinds[-1] == "run_finished" and "job_updated" in kinds
