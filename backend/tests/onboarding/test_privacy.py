from __future__ import annotations

from jhp.onboarding.privacy import PRIVACY_POINTS, PRIVACY_VERSION, privacy_notice


def test_version_fits_the_settings_column():
    assert 0 < len(PRIVACY_VERSION) <= 20


def test_notice_states_the_six_plain_claims():
    text = " ".join(privacy_notice().points).lower()
    for phrase in ("stays on your machine", "job sites", "ai provider", "apollo", "gmail", "telemetry", "network log", "delete"):
        assert phrase in text, phrase
    assert len(PRIVACY_POINTS) == 6
