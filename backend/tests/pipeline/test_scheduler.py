from datetime import datetime, timezone

from sqlalchemy import select

from contracts import tables
from contracts.api_models import ScheduleUpdate
from contracts.models import AiSettings, Settings
from jhp.pipeline.store import RunStore
from jhp.worker.scheduler import Scheduler
from tests.pipeline.conftest import FakeClock
from tests.pipeline.fakes import FakeSettingsRepo

UTC = timezone.utc


def utc(*a):
    return datetime(*a, tzinfo=UTC)


def make(engine, start, slots=("09:30", "13:30", "17:30", "21:30"), tz="Asia/Dubai", window=12, settings=None):
    clock = FakeClock(start)
    store = RunStore(engine)
    store.save_schedule(ScheduleUpdate(slot_times=list(slots), tz=tz, enabled=True, catch_up_window_h=window), start)
    return Scheduler(store, clock, FakeSettingsRepo(settings)), store, clock


def ledger(engine):
    with engine.connect() as conn:
        return [(r.slot_utc, r.status, r.trigger) for r in conn.execute(select(tables.runs).order_by(tables.runs.c.id))]


def test_nothing_happens_before_the_next_slot(engine):
    sched, store, clock = make(engine, utc(2026, 12, 9, 6, 0))  # 10:00 Dubai, next 13:30 Dubai = 09:30Z
    assert sched.tick() is None and ledger(engine) == []


def test_slot_time_queues_a_scheduled_run_and_advances(engine):
    sched, store, clock = make(engine, utc(2026, 12, 9, 6, 0))
    clock.set(utc(2026, 12, 9, 9, 30, 5))
    run_id = sched.tick()
    assert run_id and ledger(engine) == [("2026-12-09T09:30:00Z", "queued", "schedule")]
    assert store.get_schedule().next_run_at == utc(2026, 12, 9, 13, 30)
    assert sched.tick() is None  # same slot never queues twice


def test_unique_slot_no_double_run_even_if_the_cursor_is_lost(engine):
    sched, store, clock = make(engine, utc(2026, 12, 9, 6, 0))
    clock.set(utc(2026, 12, 9, 9, 31))
    sched.tick()
    store.set_next_run(utc(2026, 12, 9, 9, 30))  # simulate a crash before the cursor moved
    assert sched.tick() is None
    assert len(ledger(engine)) == 1


def test_catch_up_newest_once_after_sleep_and_older_missed_are_recorded(engine):
    sched, store, clock = make(engine, utc(2026, 12, 9, 5, 0))  # next slot 09:30 Dubai = 05:30Z
    clock.set(utc(2026, 12, 9, 15, 45))  # laptop slept ~10h: slots 05:30Z, 09:30Z, 13:30Z were missed
    assert sched.tick() is not None
    rows = ledger(engine)
    assert [(s, st) for s, st, _ in rows if st == "queued"] == [("2026-12-09T13:30:00Z", "queued")]
    assert sorted(s for s, st, _ in rows if st == "skipped_missed") == ["2026-12-09T05:30:00Z", "2026-12-09T09:30:00Z"]
    assert store.get_schedule().next_run_at == utc(2026, 12, 9, 17, 30)


def test_old_missed_outside_window_are_recorded_skipped_and_nothing_runs(engine):
    sched, store, clock = make(engine, utc(2026, 12, 9, 5, 0), window=6)
    clock.set(utc(2026, 12, 10, 3, 0))  # slept ~22h; newest missed slot 17:30Z is 9.5h ago
    assert sched.tick() is None
    assert {st for _, st, _ in ledger(engine)} == {"skipped_missed"} and len(ledger(engine)) >= 3
    assert store.active_run() is None
    assert store.get_schedule().next_run_at == utc(2026, 12, 10, 5, 30)


def test_zero_window_means_no_catch_up(engine):
    sched, store, clock = make(engine, utc(2026, 12, 9, 5, 0), window=0)
    clock.set(utc(2026, 12, 9, 7, 0))
    assert sched.tick() is None


def test_dst_spring_forward_schedules_wall_clock_time(engine):
    start = utc(2026, 3, 7, 20, 0)
    sched, store, clock = make(engine, start, slots=("09:30",), tz="America/New_York")
    assert store.get_schedule().next_run_at == utc(2026, 3, 8, 13, 30)  # EDT after the jump
    clock.set(utc(2026, 3, 8, 13, 30, 10))
    assert sched.tick() is not None
    assert store.get_schedule().next_run_at == utc(2026, 3, 9, 13, 30)


def test_dst_fall_back_runs_the_ambiguous_slot_once(engine):
    start = utc(2026, 11, 1, 3, 0)
    sched, store, clock = make(engine, start, slots=("01:30",), tz="America/New_York")
    clock.set(utc(2026, 11, 1, 5, 31))
    assert sched.tick() is not None
    clock.set(utc(2026, 11, 1, 6, 31))  # the second 01:30 (EST) must not run again
    assert sched.tick() is None
    assert len(ledger(engine)) == 1


def test_slot_while_a_run_is_active_is_recorded_skipped(engine):
    sched, store, clock = make(engine, utc(2026, 12, 9, 6, 0))
    store.create_run("manual", False, clock.now())
    clock.set(utc(2026, 12, 9, 9, 31))
    assert sched.tick() is None
    assert ("2026-12-09T09:30:00Z", "skipped_missed", "schedule") in ledger(engine)


def test_paused_until_skips_due_slots(engine):
    sched, store, clock = make(engine, utc(2026, 12, 9, 6, 0))
    store.save_schedule(ScheduleUpdate(slot_times=["09:30", "13:30"], tz="Asia/Dubai", enabled=True,
                                       paused_until=utc(2026, 12, 9, 12, 0)), clock.now())
    clock.set(utc(2026, 12, 9, 9, 31))
    assert sched.tick() is None
    assert [st for _, st, _ in ledger(engine)] == ["skipped_missed"]


def test_ai_circuit_breaker_pauses_scheduled_runs(engine):
    broken = Settings(ai=AiSettings(status="no_credit"))
    sched, store, clock = make(engine, utc(2026, 12, 9, 6, 0), settings=broken)
    clock.set(utc(2026, 12, 9, 9, 31))
    assert sched.tick() is None
    rows = ledger(engine)
    assert rows and rows[0][1] == "skipped_missed"
    with engine.connect() as conn:
        assert "ai" in conn.execute(select(tables.runs.c.notes)).scalar().lower()


def test_disabled_schedule_never_runs(engine):
    sched, store, clock = make(engine, utc(2026, 12, 9, 6, 0))
    store.save_schedule(ScheduleUpdate(slot_times=["09:30"], tz="UTC", enabled=False), clock.now())
    clock.set(utc(2026, 12, 11, 0, 0))
    assert sched.tick() is None and ledger(engine) == []


def test_missing_cursor_is_initialised_without_running(engine):
    sched, store, clock = make(engine, utc(2026, 12, 9, 6, 0))
    store.set_next_run(None)
    assert sched.tick() is None
    assert store.get_schedule().next_run_at == utc(2026, 12, 9, 9, 30)


def test_timezone_change_moves_the_slot(engine):
    sched, store, clock = make(engine, utc(2026, 12, 9, 0, 0), slots=("09:30",), tz="UTC")
    assert store.get_schedule().next_run_at == utc(2026, 12, 9, 9, 30)
    store.save_schedule(ScheduleUpdate(slot_times=["09:30"], tz="Asia/Dubai", enabled=True), clock.now())
    assert store.get_schedule().next_run_at == utc(2026, 12, 9, 5, 30)
