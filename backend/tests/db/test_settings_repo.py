from datetime import UTC, datetime

import pytest

from contracts.models import AiSettingsUpdate, SettingsUpdate, SourceTiers
from jhp.db.settings_repo import MAX_SECTION_BYTES, SettingsError, SqlSettingsRepo

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


@pytest.fixture
def repo(engine):
    return SqlSettingsRepo(engine, now=lambda: NOW)


def test_defaults_when_row_missing(repo):
    settings = repo.get()
    assert settings.ai.provider == "anthropic" and settings.ai.status == "untested"
    assert settings.sources_tiers.t2 is False and settings.privacy_ack_version is None


def test_update_section_merges_and_persists(repo):
    repo.update_section("wizard", {"step": 3})
    repo.update_section("wizard", {"data": {"a": 1}})
    assert repo.get().wizard.step == 3 and repo.get().wizard.data == {"a": 1}


def test_update_section_ai_status_for_circuit_breaker(repo):
    assert repo.update_section("ai", {"status": "invalid_key"}).ai.status == "invalid_key"
    assert repo.get().ai.models  # defaults kept


def test_update_privacy_section(repo):
    repo.update_section("privacy", {"privacy_ack_version": "1", "ack_at": NOW.isoformat()})
    assert repo.get().privacy_ack_version == "1" and repo.get().ack_at == NOW
    with pytest.raises(SettingsError):
        repo.update_section("privacy", {"wizard": {}})


def test_invalid_patch_is_rejected_and_not_written(repo):
    repo.update_section("apollo", {"enabled": True})
    with pytest.raises(SettingsError):
        repo.update_section("apollo", {"credits_per_run": 99})
    assert repo.get().apollo.credits_per_run == 10
    with pytest.raises(SettingsError):
        repo.update_section("nope", {})


def test_section_size_cap(repo):
    with pytest.raises(SettingsError, match="larger"):
        repo.update_section("ui", {"blob": "x" * (MAX_SECTION_BYTES + 1)})


def test_replace_from_user_keeps_server_owned_fields(repo):
    repo.update_section("wizard", {"step": 4})
    repo.update_section("ai", {"status": "ok"})
    updated = repo.replace_from_user(SettingsUpdate(privacy_ack_version="1", ui={"theme": "dark"},
                                                     sources_tiers=SourceTiers(t2=True)))
    assert updated.wizard.step == 4 and updated.ai.status == "ok"
    assert updated.ack_at == NOW and updated.sources_tiers.t2 is True and updated.ui == {"theme": "dark"}


def test_changing_provider_resets_key_status(repo):
    repo.update_section("ai", {"status": "ok"})
    updated = repo.replace_from_user(SettingsUpdate(ai=AiSettingsUpdate(provider="gemini")))
    assert updated.ai.status == "untested"


def test_ack_time_only_moves_when_version_changes(engine):
    times = iter([NOW, datetime(2027, 1, 1, tzinfo=UTC)])
    repo = SqlSettingsRepo(engine, now=lambda: next(times))
    repo.replace_from_user(SettingsUpdate(privacy_ack_version="1"))
    again = repo.replace_from_user(SettingsUpdate(privacy_ack_version="1", ui={"x": 1}))
    assert again.ack_at == NOW
    bumped = repo.replace_from_user(SettingsUpdate(privacy_ack_version="2"))
    assert bumped.ack_at.year == 2027
    cleared = repo.replace_from_user(SettingsUpdate())
    assert cleared.privacy_ack_version is None and cleared.ack_at is None
