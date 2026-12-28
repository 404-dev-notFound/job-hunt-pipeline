"""Shared fixtures for the WP9 tests: a real SQLite engine with the contract DDL, fakes for the cross-package ports."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from contracts import tables
from contracts.models import SECRET_NAMES, Settings, SourceTiers


class FakeClock:
    def __init__(self, now: datetime | None = None) -> None:
        self._now = now or datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)

    def now(self) -> datetime:
        return self._now

    def advance(self, **kwargs: float) -> None:
        self._now = self._now + timedelta(**kwargs)


# Names the contract does not list yet (a contract request is open for them); the real store must accept them.
EXTRA_SECRET_NAMES = ("gmail:oauth_pending", "gmail:followup_refresh_token")


class FakeSecretStore:
    """In-memory SecretStore (contracts.ports.SecretStore)."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.statuses: dict[str, tuple[str, str | None]] = {}

    def put(self, name, plaintext):
        assert name in SECRET_NAMES or name in EXTRA_SECRET_NAMES
        self.values[name] = plaintext

    def get(self, name):
        return self.values.get(name)

    def delete(self, name):
        self.values.pop(name, None)

    def set_status(self, name, status, tested_at, error_code=None):
        self.statuses[name] = (status, error_code)

    def list_info(self):
        return []


class FakeSettingsRepo:
    def __init__(self, tiers: SourceTiers | None = None) -> None:
        self.settings = Settings(sources_tiers=tiers or SourceTiers())

    def get(self):
        return self.settings

    def update_section(self, section, patch):
        data = self.settings.model_dump(mode="json")
        data[section] = {**(data[section] or {}), **patch}
        self.settings = Settings.model_validate(data)
        return self.settings


class FakeContactsRepo:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def add(self, job_id, contact, source, apollo_person_id=None, credit_used=0):
        if sum(1 for r in self.rows if r["job_id"] == job_id) >= 2:
            raise ValueError("MAX_CONTACTS")
        self.rows.append({"job_id": job_id, "contact": contact, "source": source,
                          "apollo_person_id": apollo_person_id, "credit_used": credit_used})
        return len(self.rows)

    def set_draft(self, contact_id, email_subject, email_body):
        raise AssertionError("not used by WP9")


@pytest.fixture
def engine(tmp_path: Path):
    eng = tables.create_test_engine(tmp_path / "app.sqlite")
    yield eng
    eng.dispose()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def secrets_store() -> FakeSecretStore:
    return FakeSecretStore()


@pytest.fixture
def settings_repo() -> FakeSettingsRepo:
    return FakeSettingsRepo()


def table_rows(engine, table):
    with engine.connect() as conn:
        return [dict(r._mapping) for r in conn.execute(select(table))]
