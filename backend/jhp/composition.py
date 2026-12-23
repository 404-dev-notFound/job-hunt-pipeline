"""Pieces of the composition root that the api and the worker both need (WP11).

Import-pure on purpose: no network client, no SDK, no subprocess, so `jhp.api` may import it (the egress
check follows the api's import closure). The worker-only half (LLM router, scanner client, handler
configuration) is jhp/wiring.py; the api-only half is jhp/api/wiring.py.
"""
from __future__ import annotations

from sqlalchemy import Engine, func, select

from contracts import tables
from contracts.api_models import ScheduleUpdate
from contracts.ports import Clock, SecretStore, SettingsRepo
from jhp.db.logs import TaskQueue
from jhp.onboarding.ports import SeedEntry
from jhp.onboarding.store import SqlProfileRepo
from jhp.onboarding.wizard import WizardService
from jhp.pipeline.store import RunStore


class SqlScheduleWriter:
    """The wizard's last step is the same write as PUT /api/schedule (WP6 owns the table)."""

    def __init__(self, store: RunStore, clock: Clock) -> None:
        self._store = store
        self._clock = clock

    def apply(self, update: ScheduleUpdate) -> None:
        self._store.save_schedule(update, self._clock.now())


class SqlFactsReader:
    """How many fact cards the user has confirmed: the only thing the schedule gate reads from `fact_base`."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def confirmed_count(self) -> int:
        facts = tables.fact_base
        with self._engine.connect() as conn:
            return int(conn.execute(select(func.count()).select_from(facts).where(facts.c.status == "confirmed")).scalar() or 0)


class NoSeed:
    """Placeholder until the scanner package's seed loader is wired: the wizard shows an empty seed list."""

    def load(self) -> list[SeedEntry]:
        return []


def build_wizard_service(engine: Engine, settings: SettingsRepo, secrets: SecretStore, clock: Clock,
                         seed=None, facts=None) -> WizardService:
    return WizardService(
        settings=settings, profiles=SqlProfileRepo(engine), secrets=secrets, tasks=TaskQueue(engine, clock.now),
        schedule=SqlScheduleWriter(RunStore(engine), clock), facts=facts or SqlFactsReader(engine),
        seed=seed or NoSeed(), clock=clock)
