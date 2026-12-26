"""What one scan result means for a source's health (pure: no database, no clock).

A failure is one of two kinds:
  * permanent-looking (`PERMANENT`): the board is gone, the site refuses us or wants a login. AUTO_DISABLE_AFTER of them in
    a row switch the source off; a corrected seed entry or the user switches it on again;
  * passing (everything else: network, timeout, server, blocked): never switches a source off. From AUTO_DISABLE_AFTER in a
    row it is asked less and less often (`retry_delay`), and the first good answer puts it back to normal.
Many sources failing at once is our own connection, not their fault: `is_outage` says so and nothing is counted.
"""
from __future__ import annotations

from datetime import timedelta

HEALTHY = frozenset({"reachable", "empty", "partial", "unverified_zero"})
NOT_A_FAILURE = frozenset({"rate_limited"})
PERMANENT = frozenset({"slug_gone", "robots_disallowed", "auth"})
CONNECTION = frozenset({"network", "timeout"})  # what a dead connection looks like from here
AUTO_DISABLE_AFTER = 5
FIRST_RETRY = timedelta(hours=6)
LONGEST_RETRY = timedelta(days=3)
OUTAGE_MIN_FAILURES = 3
OUTAGE_SHARE = 0.3


def is_failure(status: str) -> bool:
    return status not in HEALTHY and status not in NOT_A_FAILURE


def is_outage(statuses: list[str]) -> bool:
    """Did our own connection fail during this scan? At least three sources, and three in ten of all that answered."""
    lost = sum(status in CONNECTION for status in statuses)
    return lost >= OUTAGE_MIN_FAILURES and lost >= OUTAGE_SHARE * len(statuses)


def retry_delay(fail_count: int) -> timedelta | None:
    """How long to leave a source with a passing problem alone: 6 h, 12 h, 24 h, 48 h, then every 3 days."""
    if fail_count < AUTO_DISABLE_AFTER:
        return None
    doublings = min(fail_count - AUTO_DISABLE_AFTER, 10)
    return min(FIRST_RETRY * 2**doublings, LONGEST_RETRY)


def reason_for(status: str, count: int | None) -> str | None:
    """The reason next to a result that did not fail. `reachable` without postings: the board has openings, none is recent."""
    if status == "empty":
        return "no_openings"
    if status == "partial":
        return "more_than_read"
    if status == "rate_limited":
        return "rate_limited"
    return "no_recent_postings" if status == "reachable" and count == 0 else None
