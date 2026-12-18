"""Posting liveness state machine: unreachable is not expired.

Derived from ai-job-search (c) Mads Lorentzen, MIT (tools/rank_state.py at d554e79, the unreachable retry rule
and the deadline sweep). A posting that could not be fetched is `unreachable` and is retried on later runs. It
gives up to `expired` only after UNREACHABLE_MAX_ATTEMPTS failed attempts with at least UNREACHABLE_MIN_SPAN
between the first and the last, so a scheduled run plus a manual one on the same day cannot burn every attempt
on one outage. A rate-limited answer (HTTP 429) is neither: it never counts as an attempt. A passed deadline is
positive evidence the posting is closed and expires it at once.

State is stored in postings.liveness as JSON (dump_state / parse_state); an unreadable value is treated as
`live` with no history, never guessed.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from typing import Literal

UNREACHABLE_MAX_ATTEMPTS = 3
UNREACHABLE_MIN_SPAN = timedelta(hours=48)
FETCH_ERROR_MAX = 200
URGENT_DAYS = 7

LiveState = Literal["live", "unreachable", "expired"]
Outcome = Literal["live", "expired", "unreachable", "rate_limited"]


@dataclass(frozen=True)
class LivenessState:
    state: LiveState = "live"
    attempts: int = 0
    first_unreachable: datetime | None = None
    last_error: str | None = None
    expired_reason: str | None = None  # "unreachable" | "closed" | "deadline"


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _clean_error(error: str | None) -> str | None:
    text = " ".join(str(error or "").split())[:FETCH_ERROR_MAX]
    return text or None  # plain, bounded text: shown in reports, never acted on


def apply_outcome(state: LivenessState, outcome: Outcome, now: datetime, *, error: str | None = None,
                  closes_on: date | None = None) -> LivenessState:
    """The next state after one liveness check at `now`."""
    now = _aware(now)
    if outcome == "rate_limited":
        return state  # a 429 says nothing about the posting
    if outcome == "expired":
        return LivenessState("expired", expired_reason="closed")
    if outcome == "live":
        if closes_on is not None and closes_on < now.date():
            return LivenessState("expired", expired_reason="deadline")
        return LivenessState("live")
    # unreachable
    if closes_on is not None and closes_on < now.date():
        return LivenessState("expired", expired_reason="deadline")
    attempts = state.attempts + 1 if state.state != "expired" else 1
    first = _aware(state.first_unreachable) if state.first_unreachable and state.state == "unreachable" else now
    nxt = LivenessState("unreachable", attempts, first, _clean_error(error) or state.last_error)
    if attempts >= UNREACHABLE_MAX_ATTEMPTS and now - first >= UNREACHABLE_MIN_SPAN:
        return replace(nxt, state="expired", expired_reason="unreachable")
    return nxt


def dump_state(state: LivenessState) -> str:
    return json.dumps({
        "state": state.state,
        "attempts": state.attempts,
        "first_unreachable": state.first_unreachable.isoformat() if state.first_unreachable else None,
        "last_error": state.last_error,
        "expired_reason": state.expired_reason,
    }, separators=(",", ":"))


def parse_state(text: str | None) -> LivenessState:
    if not text:
        return LivenessState()
    try:
        raw = json.loads(text)
        first = raw.get("first_unreachable")
        state = raw.get("state", "live")
        attempts = raw.get("attempts", 0)
        if state not in ("live", "unreachable", "expired") or not isinstance(attempts, int) or isinstance(attempts, bool):
            return LivenessState()
        return LivenessState(
            state, max(0, attempts), _aware(datetime.fromisoformat(first)) if first else None,
            _clean_error(raw.get("last_error")), raw.get("expired_reason"),
        )
    except (ValueError, TypeError, AttributeError):
        return LivenessState()


def deadline_status(closes_on: date | None, today: date) -> Literal["expired", "closing_soon", "open", "unknown"]:
    """The stored-date sweep: an absent deadline is left alone, never guessed."""
    if closes_on is None:
        return "unknown"
    if closes_on < today:
        return "expired"
    return "closing_soon" if (closes_on - today).days <= URGENT_DAYS else "open"
