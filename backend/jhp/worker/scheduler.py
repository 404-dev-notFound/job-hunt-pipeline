"""Schedule loop step: turns due slots into queued runs, with sleep catch-up and a slot ledger.

`schedule.next_run_at` is the cursor: the first slot not yet handled. When the clock passes it, every slot in
[cursor, now] is due. The newest due slot runs once if it is within `catch_up_window_h`; every other due slot is
written to `runs` as 'skipped_missed' (so a laptop that slept for a day does not run N times, and the history
shows what was skipped). `runs.slot_utc` is UNIQUE, so even a lost cursor can never run a slot twice.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from contracts.ports import Clock, SettingsRepo
from jhp.pipeline.slots import next_slot_after, slots_between
from jhp.pipeline.store import RunActive, RunStore

log = logging.getLogger("jhp.worker")
MIN_WINDOW = timedelta(minutes=5)  # a window of 0 still allows a tick that fires moments after the slot
AI_BLOCKING = frozenset({"invalid_key", "no_credit", "org_not_allowed"})
TRIGGER = "schedule"


class Scheduler:
    def __init__(self, store: RunStore, clock: Clock, settings: SettingsRepo) -> None:
        self.store, self.clock, self.settings = store, clock, settings

    def tick(self) -> int | None:
        """Handle due slots. Returns the id of the run it queued, if any."""
        schedule = self.store.get_schedule()
        if not schedule.enabled:
            return None
        now = self.clock.now()
        if schedule.next_run_at is None:
            self.store.set_next_run(next_slot_after(schedule.slot_times, schedule.tz, now))
            return None
        if now < schedule.next_run_at:
            return None
        due = slots_between(schedule.slot_times, schedule.tz, schedule.next_run_at - timedelta(seconds=1), now)
        queued = self._handle(due, schedule, now)
        self.store.set_next_run(next_slot_after(schedule.slot_times, schedule.tz, now))
        return queued

    def _skip(self, slots: list[datetime], now: datetime, note: str) -> None:
        for slot in slots:
            self.store.record_slot(TRIGGER, slot, "skipped_missed", now, note)

    def _handle(self, due: list[datetime], schedule, now: datetime) -> int | None:
        if not due:
            return None
        if schedule.paused_until and now < schedule.paused_until:
            self._skip(due, now, "schedule paused")
            return None
        if self.settings.get().ai.status in AI_BLOCKING:
            self._skip(due, now, "AI provider paused (key or credit problem)")
            return None
        newest = due[-1]
        window = max(timedelta(hours=schedule.catch_up_window_h), MIN_WINDOW)
        if now - newest > window:
            self._skip(due, now, "missed; outside the catch-up window")
            return None
        self._skip(due[:-1], now, "missed; the newest slot ran instead")
        try:
            run_id = self.store.create_run(TRIGGER, False, now, slot_utc=newest)
        except RunActive:
            self._skip([newest], now, "previous run still active")
            return None
        if run_id is not None:
            log.info("scheduled run queued", extra={"run_id": run_id})
        return run_id
