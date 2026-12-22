from datetime import datetime, timezone

import pytest

from contracts.api_models import ScheduleUpdate
from jhp.pipeline.store import MAX_STEP_ATTEMPTS, RunStore

UTC = timezone.utc
T0 = datetime(2026, 12, 9, 6, 0, tzinfo=UTC)


@pytest.fixture
def store(engine):
    return RunStore(engine)


def test_default_schedule_is_created_disabled(store):
    schedule = store.get_schedule()
    assert schedule.enabled is False
    assert schedule.slot_times == ["09:30", "13:30", "17:30", "21:30"]
    assert schedule.next_run_at is None


def test_save_schedule_sets_next_run_at_from_now(store):
    saved = store.save_schedule(
        ScheduleUpdate(slot_times=["09:30"], tz="Asia/Dubai", enabled=True, catch_up_window_h=6), T0)
    assert saved.next_run_at == datetime(2026, 12, 9, 5, 30, tzinfo=UTC) + __import__("datetime").timedelta(days=1)
    assert saved.catch_up_window_h == 6


def test_disabled_schedule_has_no_next_run(store):
    saved = store.save_schedule(ScheduleUpdate(slot_times=["09:30"], tz="UTC", enabled=False), T0)
    assert saved.next_run_at is None


def test_bad_timezone_is_rejected(store):
    with pytest.raises(ValueError):
        store.save_schedule(ScheduleUpdate(slot_times=["09:30"], tz="Mars/Base", enabled=True), T0)


def test_create_run_and_single_active_run(store):
    first = store.create_run("manual", dry_run=False, now=T0)
    assert first is not None
    assert store.active_run().id == first
    with pytest.raises(store.RunActive):
        store.create_run("manual", dry_run=False, now=T0)


def test_slot_utc_is_unique_so_a_slot_never_runs_twice(store):
    slot = datetime(2026, 12, 9, 5, 30, tzinfo=UTC)
    assert store.create_run("schedule", dry_run=False, now=T0, slot_utc=slot) is not None
    assert store.record_slot("schedule", slot, "skipped_missed", T0, "again") is None


def test_claim_queued_run_marks_running_once(store):
    run_id = store.create_run("manual", dry_run=True, now=T0)
    claimed = store.claim_queued_run(T0)
    assert claimed.id == run_id and claimed.status == "running" and claimed.dry_run is True
    assert store.claim_queued_run(T0) is None


def test_step_lifecycle_and_idempotent_begin(store):
    run_id = store.create_run("manual", dry_run=False, now=T0)
    step = store.begin_step(run_id, "scan", "", "stage", T0)
    assert step.attempts == 1 and not step.done
    store.finish_step(step.id, "succeeded", T0)
    again = store.begin_step(run_id, "scan", "", "stage", T0)
    assert again.done and again.attempts == 1  # a succeeded step is never re-run


def test_interrupted_step_is_retried_until_the_attempt_cap(store):
    run_id = store.create_run("manual", dry_run=False, now=T0)
    for expected in range(1, MAX_STEP_ATTEMPTS + 1):
        step = store.begin_step(run_id, "tailor_cv", "J-0001", "job", T0)
        assert step.attempts == expected and not step.exhausted
    assert store.begin_step(run_id, "tailor_cv", "J-0001", "job", T0).exhausted


def test_pending_steps_are_the_resumable_worklist(store):
    run_id = store.create_run("manual", dry_run=False, now=T0)
    store.add_pending_steps(run_id, "triage", ["J-0001", "J-0002"], "job")
    store.add_pending_steps(run_id, "triage", ["J-0001", "J-0003"], "job")  # idempotent
    assert [s.job_id for s in store.open_steps(run_id, "triage")] == ["J-0001", "J-0002", "J-0003"]
    done = store.begin_step(run_id, "triage", "J-0002", "job", T0)
    store.finish_step(done.id, "succeeded", T0)
    assert [s.job_id for s in store.open_steps(run_id, "triage")] == ["J-0001", "J-0003"]


def test_finish_run_writes_totals_and_clears_active(store):
    run_id = store.create_run("manual", dry_run=False, now=T0)
    store.add_counts(run_id, {"scanned": 3})
    store.add_counts(run_id, {"scanned": 2, "new": 1})
    store.finish_run(run_id, "partial", T0, skipped=["scan: timeout"], tokens_in=10, tokens_out=5,
                     est_cost_usd=0.02, apollo_credits=1, notes="n")
    run = store.get_run(run_id)
    assert run.status == "partial" and run.counts == {"scanned": 5, "new": 1}
    assert run.skipped == ["scan: timeout"] and run.est_cost_usd == 0.02 and run.apollo_credits == 1
    assert store.active_run() is None


def test_list_runs_newest_first_with_paging(store):
    ids = []
    for _ in range(3):
        run_id = store.create_run("manual", dry_run=False, now=T0)
        store.finish_run(run_id, "succeeded", T0)
        ids.append(run_id)
    assert [r.id for r in store.list_runs(limit=2, offset=0)] == [ids[2], ids[1]]
    assert [r.id for r in store.list_runs(limit=2, offset=2)] == [ids[0]]


def test_get_unknown_run_is_none(store):
    assert store.get_run(999) is None
