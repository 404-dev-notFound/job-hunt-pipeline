"""Persistence for the tables WP6 owns: schedule, runs, run_steps (SQLAlchemy Core, parameterised only).

Idempotency lives here: run_steps is UNIQUE(run_id, name, job_id), `begin_step` upserts and counts
attempts, and a step that already succeeded is reported as `done` so callers never repeat its work.
Every write uses `write_transaction` (BEGIN IMMEDIATE): the api and the worker both write here, and a deferred transaction
that reads first fails at once with 'database is locked' instead of waiting for the other writer.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Engine, insert, select, update
from sqlalchemy.exc import IntegrityError

from contracts import tables
from contracts.api_models import Schedule, ScheduleUpdate
from contracts.models import Run, RunStatus
from jhp.db.engine import write_transaction
from jhp.pipeline.clock import from_iso, to_iso
from jhp.pipeline.redact import redact
from jhp.pipeline.slots import next_slot_after, parse_slot_times, zone_for

MAX_STEP_ATTEMPTS = 3
ACTIVE_STATUSES = ("queued", "running")
DONE_STATUSES = ("succeeded", "skipped")
RUN_LEVEL = tables.RUN_LEVEL_JOB_ID
DEFAULT_SLOTS = "09:30,13:30,17:30,21:30"


class RunActive(Exception):
    """Another run is queued or running (at most one at a time)."""


@dataclass(frozen=True)
class StepState:
    id: int
    run_id: int
    name: str
    job_id: str
    status: str
    attempts: int
    done: bool = False
    exhausted: bool = False


def _run_from_row(row) -> Run:
    return Run(
        id=row.id, trigger=row.trigger, slot_utc=from_iso(row.slot_utc), dry_run=bool(row.dry_run), status=row.status,
        started_at=from_iso(row.started_at), finished_at=from_iso(row.finished_at),
        counts=json.loads(row.counts) if row.counts else {}, skipped=json.loads(row.skipped) if row.skipped else [],
        tokens_in=row.tokens_in or 0, tokens_out=row.tokens_out or 0, est_cost_usd=row.est_cost_usd or 0.0,
        apollo_credits=row.apollo_credits or 0, notes=row.notes,
    )


class RunStore:
    RunActive = RunActive

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    # ------------------------------------------------------------------ schedule

    def get_schedule(self) -> Schedule:
        with write_transaction(self.engine) as conn:
            conn.execute(insert(tables.schedule).prefix_with("OR IGNORE").values(id=1))
            row = conn.execute(select(tables.schedule).where(tables.schedule.c.id == 1)).one()
        return Schedule(
            slot_times=row.slot_times.split(","), tz=row.tz, enabled=bool(row.enabled),
            paused_until=from_iso(row.paused_until), catch_up_window_h=row.catch_up_window_h,
            next_run_at=from_iso(row.next_run_at), last_run_at=from_iso(row.last_run_at),
        )

    def save_schedule(self, body: ScheduleUpdate, now: datetime) -> Schedule:
        zone_for(body.tz)
        parse_slot_times(body.slot_times)
        slots = ",".join(sorted(set(body.slot_times)))
        next_run = next_slot_after(body.slot_times, body.tz, now) if body.enabled else None
        self.get_schedule()
        with write_transaction(self.engine) as conn:
            conn.execute(update(tables.schedule).where(tables.schedule.c.id == 1).values(
                slot_times=slots, tz=body.tz, enabled=int(body.enabled),
                paused_until=to_iso(body.paused_until) if body.paused_until else None,
                catch_up_window_h=body.catch_up_window_h, next_run_at=to_iso(next_run) if next_run else None))
        return self.get_schedule()

    def set_next_run(self, next_run_at: datetime | None) -> None:
        with write_transaction(self.engine) as conn:
            conn.execute(update(tables.schedule).where(tables.schedule.c.id == 1).values(
                next_run_at=to_iso(next_run_at) if next_run_at else None))

    def set_last_run(self, when: datetime) -> None:
        with write_transaction(self.engine) as conn:
            conn.execute(update(tables.schedule).where(tables.schedule.c.id == 1).values(last_run_at=to_iso(when)))

    # ------------------------------------------------------------------ runs

    def create_run(self, trigger: str, dry_run: bool, now: datetime, slot_utc: datetime | None = None) -> int | None:
        """Queue a run. Raises RunActive when one is queued or running; returns None when `slot_utc` is taken."""
        try:
            with write_transaction(self.engine) as conn:
                if conn.execute(select(tables.runs.c.id).where(tables.runs.c.status.in_(ACTIVE_STATUSES))).first():
                    raise RunActive()
                result = conn.execute(insert(tables.runs).values(
                    trigger=trigger, slot_utc=to_iso(slot_utc) if slot_utc else None, dry_run=int(dry_run),
                    status="queued", counts="{}", skipped="[]"))
                return int(result.inserted_primary_key[0])
        except IntegrityError:
            return None

    def record_slot(self, trigger: str, slot_utc: datetime, status: RunStatus, now: datetime, note: str) -> int | None:
        """Ledger row for a slot that did not run (skipped_missed). None when the slot already has a row."""
        try:
            with write_transaction(self.engine) as conn:
                result = conn.execute(insert(tables.runs).values(
                    trigger=trigger, slot_utc=to_iso(slot_utc), dry_run=0, status=status, started_at=to_iso(now),
                    finished_at=to_iso(now), counts="{}", skipped="[]", notes=note[:500]))
                return int(result.inserted_primary_key[0])
        except IntegrityError:
            return None

    def active_run(self) -> Run | None:
        with self.engine.connect() as conn:
            row = conn.execute(select(tables.runs).where(tables.runs.c.status.in_(ACTIVE_STATUSES))
                               .order_by(tables.runs.c.id).limit(1)).first()
        return _run_from_row(row) if row else None

    def running_runs(self) -> list[Run]:
        with self.engine.connect() as conn:
            rows = conn.execute(select(tables.runs).where(tables.runs.c.status == "running")
                                .order_by(tables.runs.c.id)).all()
        return [_run_from_row(r) for r in rows]

    def claim_queued_run(self, now: datetime) -> Run | None:
        with write_transaction(self.engine) as conn:
            row = conn.execute(select(tables.runs).where(tables.runs.c.status == "queued")
                               .order_by(tables.runs.c.id).limit(1)).first()
            if row is None:
                return None
            claimed = conn.execute(update(tables.runs).where(
                tables.runs.c.id == row.id, tables.runs.c.status == "queued").values(
                status="running", started_at=to_iso(now)))
            if claimed.rowcount != 1:
                return None
            fresh = conn.execute(select(tables.runs).where(tables.runs.c.id == row.id)).one()
        return _run_from_row(fresh)

    def get_run(self, run_id: int) -> Run | None:
        with self.engine.connect() as conn:
            row = conn.execute(select(tables.runs).where(tables.runs.c.id == run_id)).first()
        return _run_from_row(row) if row else None

    def list_runs(self, limit: int, offset: int) -> list[Run]:
        with self.engine.connect() as conn:
            rows = conn.execute(select(tables.runs).order_by(tables.runs.c.id.desc()).limit(limit).offset(offset)).all()
        return [_run_from_row(r) for r in rows]

    def add_counts(self, run_id: int, delta: dict[str, int]) -> None:
        with write_transaction(self.engine) as conn:
            current = conn.execute(select(tables.runs.c.counts).where(tables.runs.c.id == run_id)).scalar() or "{}"
            merged = json.loads(current)
            for key, value in delta.items():
                merged[key] = int(merged.get(key, 0)) + int(value)
            conn.execute(update(tables.runs).where(tables.runs.c.id == run_id).values(counts=json.dumps(merged)))

    def add_apollo_credits(self, run_id: int, credits: int) -> None:
        with write_transaction(self.engine) as conn:
            conn.execute(update(tables.runs).where(tables.runs.c.id == run_id).values(
                apollo_credits=(tables.runs.c.apollo_credits + max(0, credits))))

    def finish_run(self, run_id: int, status: RunStatus, now: datetime, skipped: list[str] | None = None,
                   tokens_in: int = 0, tokens_out: int = 0, est_cost_usd: float = 0.0, apollo_credits: int = 0,
                   notes: str | None = None) -> None:
        values = {"status": status, "finished_at": to_iso(now), "tokens_in": tokens_in, "tokens_out": tokens_out,
                  "est_cost_usd": est_cost_usd, "apollo_credits": apollo_credits}
        if skipped is not None:
            values["skipped"] = json.dumps(skipped[:50])
        if notes is not None:
            values["notes"] = redact(notes, 500)
        with write_transaction(self.engine) as conn:
            conn.execute(update(tables.runs).where(tables.runs.c.id == run_id).values(**values))

    # ------------------------------------------------------------------ steps

    def add_pending_steps(self, run_id: int, name: str, job_ids: list[str], kind: str) -> None:
        with write_transaction(self.engine) as conn:
            for job_id in job_ids:
                conn.execute(insert(tables.run_steps).prefix_with("OR IGNORE").values(
                    run_id=run_id, name=name, kind=kind, job_id=job_id, status="pending", attempts=0))

    def begin_step(self, run_id: int, name: str, job_id: str, kind: str, now: datetime) -> StepState:
        with write_transaction(self.engine) as conn:
            conn.execute(insert(tables.run_steps).prefix_with("OR IGNORE").values(
                run_id=run_id, name=name, kind=kind, job_id=job_id, status="pending", attempts=0))
            row = conn.execute(select(tables.run_steps).where(
                tables.run_steps.c.run_id == run_id, tables.run_steps.c.name == name,
                tables.run_steps.c.job_id == job_id)).one()
            attempts = row.attempts or 0
            if row.status in DONE_STATUSES:
                return StepState(row.id, run_id, name, job_id, row.status, attempts, done=True)
            if attempts >= MAX_STEP_ATTEMPTS:
                conn.execute(update(tables.run_steps).where(tables.run_steps.c.id == row.id).values(
                    status="failed", finished_at=to_iso(now), error_code="attempts_exhausted"))
                return StepState(row.id, run_id, name, job_id, "failed", attempts, exhausted=True)
            conn.execute(update(tables.run_steps).where(tables.run_steps.c.id == row.id).values(
                status="running", attempts=attempts + 1, started_at=to_iso(now), finished_at=None,
                error_code=None, error_detail=None))
        return StepState(row.id, run_id, name, job_id, "running", attempts + 1)

    def finish_step(self, step_id: int, status: str, now: datetime, error_code: str | None = None,
                    error_detail: str | None = None, model: str | None = None, tokens_in: int | None = None,
                    tokens_out: int | None = None) -> None:
        with write_transaction(self.engine) as conn:
            conn.execute(update(tables.run_steps).where(tables.run_steps.c.id == step_id).values(
                status=status, finished_at=to_iso(now), error_code=error_code,
                error_detail=redact(error_detail, 500) if error_detail else None, model=model,
                tokens_in=tokens_in, tokens_out=tokens_out))

    def open_steps(self, run_id: int, name: str) -> list[StepState]:
        """Steps of `name` that still have work to do (pending, running after a crash, or failed with attempts left)."""
        with self.engine.connect() as conn:
            rows = conn.execute(select(tables.run_steps).where(
                tables.run_steps.c.run_id == run_id, tables.run_steps.c.name == name,
                tables.run_steps.c.status.notin_(DONE_STATUSES)).order_by(tables.run_steps.c.id)).all()
        return [StepState(r.id, run_id, name, r.job_id, r.status, r.attempts or 0,
                          exhausted=(r.attempts or 0) >= MAX_STEP_ATTEMPTS and r.status == "failed")
                for r in rows]

    def steps_for_run(self, run_id: int) -> list:
        with self.engine.connect() as conn:
            return list(conn.execute(select(tables.run_steps).where(tables.run_steps.c.run_id == run_id)
                                     .order_by(tables.run_steps.c.id)).all())

    def step_status(self, run_id: int, name: str, job_id: str = RUN_LEVEL) -> str | None:
        with self.engine.connect() as conn:
            return conn.execute(select(tables.run_steps.c.status).where(
                tables.run_steps.c.run_id == run_id, tables.run_steps.c.name == name,
                tables.run_steps.c.job_id == job_id)).scalar()
