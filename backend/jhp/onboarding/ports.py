"""Ports the onboarding package needs from packages that own other tables or services.

Contract requests (see the WP8 report): the schedule table belongs to WP6 and fact_base to WP5, and
contracts/ports.py has no repository port for either, so these small Protocols stay local. jhp/wiring.py
(WP11) binds real implementations; tests use the in-memory fakes of backend/tests/onboarding/fakes.py.
"""
from __future__ import annotations

from typing import Annotated, Any, Protocol, runtime_checkable

from pydantic import Field, StringConstraints

from contracts.api_models import ScheduleUpdate
from contracts.models import Contract, TaskKind


class SeedEntry(Contract):
    """One employer of the shared seed (seeds/uae), as WP2's loader reports it."""

    seed_id: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    name: str = Field(max_length=200)
    sector: str | None = Field(None, max_length=80)
    region: str | None = Field(None, max_length=40)
    ats: str | None = Field(None, max_length=40)
    is_agency: bool = False


@runtime_checkable
class SeedLoader(Protocol):
    """WP2 fills this from seeds/uae (versioned yml files); the wizard only reads it."""

    def load(self) -> list[SeedEntry]: ...


@runtime_checkable
class TaskQueue(Protocol):
    """INSERT-only into `tasks` (SHARED_WRITERS: kind, payload, created_at); WP6 runs the task."""

    def enqueue(self, kind: TaskKind, payload: dict[str, Any]) -> int: ...

    def status(self, task_id: int) -> str | None:
        """The task's status, or None when there is no such task (a read; WP6 stays the only writer of it)."""
        ...


@runtime_checkable
class ScheduleWriter(Protocol):
    """WP6 owns `schedule`; this is the one write the wizard's last step needs (equivalent to PUT /api/schedule)."""

    def apply(self, update: ScheduleUpdate) -> None: ...

    def enabled(self) -> bool:
        """Whether automatic runs are on right now (a read)."""
        ...


@runtime_checkable
class FactsReader(Protocol):
    """WP5 owns `fact_base`; the schedule gate only needs the number of confirmed cards."""

    def confirmed_count(self) -> int: ...
