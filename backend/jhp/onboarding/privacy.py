"""The plain-language privacy notice of wizard step 0 and its version.

The ack is stored as settings.privacy_ack_version and settings.ack_at. Bump PRIVACY_VERSION whenever the
claims change: an older acknowledgement then no longer counts and the wizard asks again. The frontend
shows the same six points (frontend/src/features/wizard/privacy.ts, checked by a conformance test).
"""
from __future__ import annotations

from contracts.models import Contract

PRIVACY_VERSION = "2026-12-28.1"

PRIVACY_POINTS: tuple[str, ...] = (
    "Your CV, keys, jobs and notes are stored on your machine.",
    "Your CV and job postings go to the AI service you select. The app also contacts job sites and the integrations you enable.",
    "Nothing is sent to the people who made this app: there is no telemetry, no analytics and no crash reporting.",
    "You submit your own applications and LinkedIn messages. Gmail sends follow-ups only when you enable sending and schedule one for a job.",
    "The network log on the Privacy screen lists the hosts the app contacted, except for two cases: the first check of a careers page you add, and a pasted link that could not be loaded.",
    "You can export all your data or delete everything at any time from the Privacy screen.",
)


class PrivacyNotice(Contract):
    version: str
    points: list[str]


def privacy_notice() -> PrivacyNotice:
    return PrivacyNotice(version=PRIVACY_VERSION, points=list(PRIVACY_POINTS))
