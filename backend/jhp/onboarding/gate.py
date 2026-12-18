"""The rule that the schedule cannot be enabled early (LFD section 3).

Enabling needs: the current privacy notice acknowledged, an AI key whose test came back ok, at least one
confirmed fact card, and targets (titles and locations). WP6's PUT /api/schedule should call
`schedule_blockers` too when `enabled` is true (contract request in the WP8 report).
"""
from __future__ import annotations

from contracts.models import Profile, Settings
from jhp.onboarding.privacy import PRIVACY_VERSION

BLOCKER_MESSAGES: dict[str, str] = {
    "privacy_not_acknowledged": "Read and acknowledge the privacy notice first.",
    "ai_key_not_ok": "Test your AI key successfully before turning the schedule on.",
    "no_confirmed_facts": "Confirm at least one fact from your CV first.",
    "no_target_titles": "Add at least one target job title first.",
    "no_target_locations": "Add at least one target location first.",
}


def schedule_blockers(settings: Settings, profile: Profile, confirmed_facts: int) -> list[str]:
    """Codes (keys of BLOCKER_MESSAGES) that stop the schedule from being enabled; empty means go."""
    blockers: list[str] = []
    if settings.privacy_ack_version != PRIVACY_VERSION:
        blockers.append("privacy_not_acknowledged")
    if settings.ai.status != "ok":
        blockers.append("ai_key_not_ok")
    if confirmed_facts < 1:
        blockers.append("no_confirmed_facts")
    if not profile.target_titles:
        blockers.append("no_target_titles")
    if not profile.target_locations:
        blockers.append("no_target_locations")
    return blockers
