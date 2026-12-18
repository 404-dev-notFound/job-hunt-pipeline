import json
from datetime import date, datetime, timedelta, timezone

import pytest
from jhp.scoring.rank_state import (
    LivenessState,
    apply_outcome,
    deadline_status,
    dump_state,
    parse_state,
)

T0 = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)


def run(outcomes):
    """outcomes: list of (hours_after_T0, outcome[, error])"""
    state = LivenessState()
    for step in outcomes:
        hours, outcome, *rest = step
        state = apply_outcome(state, outcome, T0 + timedelta(hours=hours), error=rest[0] if rest else None)
    return state


def test_three_unreachable_48h_expires():
    state = run([(0, "unreachable"), (24, "unreachable"), (48, "unreachable")])
    assert state.state == "expired" and state.expired_reason == "unreachable" and state.attempts == 3


def test_three_attempts_inside_48h_stay_unreachable():
    state = run([(0, "unreachable"), (1, "unreachable"), (2, "unreachable"), (47, "unreachable")])
    assert state.state == "unreachable" and state.attempts == 4


def test_two_attempts_after_a_long_gap_stay_unreachable():
    assert run([(0, "unreachable"), (200, "unreachable")]).state == "unreachable"


def test_single_429_never_expires_and_never_counts():
    assert run([(0, "rate_limited")]) == LivenessState()
    state = run([(0, "unreachable"), (1, "rate_limited"), (2, "rate_limited"), (60, "rate_limited")])
    assert state.state == "unreachable" and state.attempts == 1


def test_rate_limits_between_failures_do_not_advance_the_clock_or_count():
    state = run([(0, "unreachable"), (30, "rate_limited"), (49, "unreachable"), (50, "rate_limited"), (60, "unreachable")])
    assert state.attempts == 3 and state.state == "expired"


def test_a_live_answer_resets_the_history():
    state = run([(0, "unreachable"), (24, "unreachable"), (30, "live"), (60, "unreachable")])
    assert state.state == "unreachable" and state.attempts == 1 and state.first_unreachable == T0 + timedelta(hours=60)


def test_explicit_expired_is_final_and_clears_history():
    state = run([(0, "unreachable"), (5, "expired")])
    assert state.state == "expired" and state.expired_reason == "closed" and state.attempts == 0


def test_passed_deadline_expires_even_when_unreachable_or_live():
    yesterday = (T0 - timedelta(days=1)).date()
    assert apply_outcome(LivenessState(), "unreachable", T0, closes_on=yesterday).expired_reason == "deadline"
    assert apply_outcome(LivenessState(), "live", T0, closes_on=yesterday).state == "expired"
    assert apply_outcome(LivenessState(), "live", T0, closes_on=T0.date()).state == "live"


def test_error_text_is_bounded_and_flattened():
    state = run([(0, "unreachable", "boom\n" + "x" * 500)])
    assert "\n" not in state.last_error and len(state.last_error) == 200


def test_a_later_failure_without_text_keeps_the_last_error():
    state = run([(0, "unreachable", "timeout"), (1, "unreachable")])
    assert state.last_error == "timeout"


def test_state_round_trips_through_json():
    state = run([(0, "unreachable", "dns"), (24, "unreachable")])
    assert parse_state(dump_state(state)) == state


@pytest.mark.parametrize("bad", [None, "", "not json", "[]", json.dumps({"state": "weird"}), json.dumps({"attempts": "x"}),
                                 json.dumps({"state": "unreachable", "attempts": True}),
                                 json.dumps({"first_unreachable": "garbage"})])
def test_unreadable_state_is_live_with_no_history(bad):
    assert parse_state(bad) == LivenessState()


@pytest.mark.parametrize(
    ("closes", "status"),
    [(None, "unknown"), (date(2026, 12, 9), "expired"), (date(2026, 12, 10), "closing_soon"), (date(2026, 12, 17), "closing_soon"),
     (date(2026, 12, 18), "open")],
)
def test_deadline_sweep(closes, status):
    assert deadline_status(closes, date(2026, 12, 10)) == status
