from __future__ import annotations

from jhp.onboarding.privacy import PRIVACY_POINTS, PRIVACY_VERSION, privacy_notice


def test_version_fits_the_settings_column():
    assert 0 < len(PRIVACY_VERSION) <= 20


def test_notice_states_the_six_plain_claims():
    text = " ".join(privacy_notice().points).lower()
    for phrase in ("stored on your machine", "job sites", "ai service you select", "gmail", "enable sending",
                   "linkedin", "telemetry", "network log", "delete"):
        assert phrase in text, phrase
    assert len(PRIVACY_POINTS) == 6


def test_the_notice_names_what_the_network_log_leaves_out():
    point = next(p for p in PRIVACY_POINTS if "network log" in p)
    assert "every" not in point.lower()
    assert "careers page" in point and "pasted link" in point
