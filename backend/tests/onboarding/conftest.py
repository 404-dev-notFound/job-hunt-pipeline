from __future__ import annotations

import pytest
from sqlalchemy import Engine

from contracts import tables
from contracts.models import AiSettings
from jhp.onboarding.privacy import PRIVACY_VERSION
from jhp.onboarding.store import SqlProfileRepo
from jhp.onboarding.wizard import WizardService

from .fakes import FakeClock, FakeFacts, FakeScheduleWriter, FakeSecretStore, FakeSeed, FakeSettingsRepo, FakeTaskQueue

CANARY_KEY = "sk-ant-api03-CANARYCANARYCANARY0123456789"


class Harness:
    """A WizardService wired to fakes, with the fakes exposed for assertions."""

    def __init__(self, engine: Engine) -> None:
        self.settings = FakeSettingsRepo()
        self.profiles = SqlProfileRepo(engine)
        self.secrets = FakeSecretStore(**{"ai__anthropic": CANARY_KEY})
        self.tasks = FakeTaskQueue()
        self.schedule = FakeScheduleWriter()
        self.facts = FakeFacts(confirmed=0)
        self.seed = FakeSeed()
        self.service = WizardService(
            settings=self.settings, profiles=self.profiles, secrets=self.secrets, tasks=self.tasks,
            schedule=self.schedule, facts=self.facts, seed=self.seed, clock=FakeClock(),
        )

    def acknowledge(self) -> None:
        self.settings.update_section("privacy", {"privacy_ack_version": PRIVACY_VERSION, "ack_at": "2026-12-10T08:30:00Z"})

    def ai_ok(self) -> None:
        current = self.settings.get().ai
        self.settings.update_section("ai", AiSettings(**{**current.model_dump(), "status": "ok"}).model_dump(mode="json"))

    def ready_for_schedule(self) -> None:
        from contracts.models import ProfileUpdate

        self.acknowledge()
        self.ai_ok()
        self.facts.confirmed = 5
        self.profiles.update(ProfileUpdate(target_titles=["ML Engineer"], target_locations=["Dubai"], template_id="ai-ml"))


@pytest.fixture
def engine(tmp_path):
    return tables.create_test_engine(tmp_path / "app.sqlite")


@pytest.fixture
def h(engine) -> Harness:
    return Harness(engine)


@pytest.fixture
def anyio_backend():
    return "asyncio"
