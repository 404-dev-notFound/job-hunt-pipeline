"""In-memory fakes of the ports the onboarding package consumes (no network, no database)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from contracts.api_models import ScheduleUpdate
from contracts.models import (
    SECRET_NAMES,
    SecretInfo,
    SecretStatus,
    Settings,
    TaskKind,
)
from jhp.onboarding.ports import SeedEntry

FIXED_NOW = datetime(2026, 12, 10, 8, 30, tzinfo=timezone.utc)


class FakeClock:
    def now(self) -> datetime:
        return FIXED_NOW


class FakeSettingsRepo:
    """Implements ports.SettingsRepo: merges a patch into one section and validates the whole row."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.state = (settings or Settings()).model_dump(mode="json")
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def get(self) -> Settings:
        return Settings.model_validate(self.state)

    def update_section(self, section: str, patch: dict[str, Any]) -> Settings:
        self.calls.append((section, patch))
        if section == "privacy":
            candidate = {**self.state, **patch}
        else:
            candidate = {**self.state, section: {**self.state[section], **patch}}
        validated = Settings.model_validate(candidate)  # raises before anything is stored
        self.state = validated.model_dump(mode="json")
        return validated


class FakeSecretStore:
    def __init__(self, **plaintexts: str) -> None:
        self.values = {name.replace("__", ":"): value for name, value in plaintexts.items()}
        self.status: dict[str, SecretStatus] = {}

    def put(self, name: str, plaintext: str) -> None:
        self.values[name] = plaintext

    def get(self, name: str) -> str | None:
        return self.values.get(name)

    def delete(self, name: str) -> None:
        self.values.pop(name, None)

    def set_status(self, name, status, tested_at, error_code=None) -> None:
        self.status[name] = status

    def list_info(self) -> list[SecretInfo]:
        return [
            SecretInfo(name=name, last4=self.values[name][-4:], status=self.status.get(name, "untested"))
            for name in SECRET_NAMES
            if name in self.values
        ]


class FakeTaskQueue:
    def __init__(self) -> None:
        self.tasks: list[tuple[int, TaskKind, dict[str, Any]]] = []
        self.statuses: dict[int, str | None] = {}

    def enqueue(self, kind: TaskKind, payload: dict[str, Any]) -> int:
        task_id = len(self.tasks) + 1
        self.tasks.append((task_id, kind, payload))
        return task_id

    def status(self, task_id: int) -> str | None:
        return self.statuses.get(task_id, "queued")

    def kinds(self) -> list[TaskKind]:
        return [kind for _, kind, _ in self.tasks]


class FakeScheduleWriter:
    def __init__(self) -> None:
        self.applied: list[ScheduleUpdate] = []

    def apply(self, update: ScheduleUpdate) -> None:
        self.applied.append(update)

    def enabled(self) -> bool:
        return bool(self.applied and self.applied[-1].enabled)


class FakeFacts:
    def __init__(self, confirmed: int = 0) -> None:
        self.confirmed = confirmed

    def confirmed_count(self) -> int:
        return self.confirmed


class FakeSeed:
    def __init__(self, entries: list[SeedEntry] | None = None) -> None:
        self.entries = entries if entries is not None else [
            SeedEntry(seed_id="uae/example-airlines", name="Example Airlines", sector="aviation", region="UAE", ats="workday"),
            SeedEntry(seed_id="uae/example-bank", name="Example Bank", sector="banking", region="UAE", ats="greenhouse"),
            SeedEntry(seed_id="uae/example-recruiters", name="Example Recruiters", sector="staffing", region="UAE",
                      ats="lever", is_agency=True),
        ]

    def load(self) -> list[SeedEntry]:
        return list(self.entries)
