"""'schedule needs AI ok' and the other conditions of the enable gate."""
from __future__ import annotations

from contracts.models import AiSettings, Profile, Settings
from jhp.onboarding.gate import schedule_blockers
from jhp.onboarding.privacy import PRIVACY_VERSION

READY_PROFILE = Profile(target_titles=["ML Engineer"], target_locations=["Dubai"])


def _settings(status="ok", ack=PRIVACY_VERSION) -> Settings:
    return Settings(privacy_ack_version=ack, ai=AiSettings(status=status))


def test_ready_has_no_blockers():
    assert schedule_blockers(_settings(), READY_PROFILE, confirmed_facts=3) == []


def test_ai_key_not_ok_blocks_every_status_but_ok():
    for status in ("untested", "invalid_key", "no_credit", "rate_limited", "org_not_allowed", "network"):
        assert "ai_key_not_ok" in schedule_blockers(_settings(status=status), READY_PROFILE, confirmed_facts=3)


def test_each_missing_condition_is_reported():
    blockers = schedule_blockers(_settings(status="untested", ack=None), Profile(), confirmed_facts=0)
    assert set(blockers) == {
        "privacy_not_acknowledged", "ai_key_not_ok", "no_confirmed_facts", "no_target_titles", "no_target_locations",
    }


def test_old_privacy_version_does_not_count():
    assert "privacy_not_acknowledged" in schedule_blockers(_settings(ack="2000-01-01.1"), READY_PROFILE, confirmed_facts=3)
