from datetime import datetime, timezone

import pytest

from jhp.pipeline.slots import next_slot_after, slots_between

UTC = timezone.utc


def utc(*args):
    return datetime(*args, tzinfo=UTC)


def test_dubai_slots_have_no_dst_and_are_utc_plus_four():
    got = slots_between(["09:30", "21:30"], "Asia/Dubai", utc(2026, 12, 9, 0), utc(2026, 12, 10, 0))
    assert got == [utc(2026, 12, 9, 5, 30), utc(2026, 12, 9, 17, 30)]


def test_interval_is_open_at_start_closed_at_end():
    start, end = utc(2026, 12, 9, 5, 30), utc(2026, 12, 9, 17, 30)
    assert slots_between(["09:30", "21:30"], "Asia/Dubai", start, end) == [end]


def test_dst_spring_forward_gap_slot_moves_to_first_valid_instant_and_is_unique():
    # US clocks jump 02:00 -> 03:00 on 2026-03-08. 02:30 does not exist; 03:30 does. Both map to 07:30Z.
    got = slots_between(["02:30", "03:30"], "America/New_York", utc(2026, 3, 8, 0), utc(2026, 3, 9, 0))
    assert got == [utc(2026, 3, 8, 7, 30)]


def test_dst_spring_forward_day_keeps_wall_clock_after_the_jump():
    before = slots_between(["09:30"], "America/New_York", utc(2026, 3, 7, 0), utc(2026, 3, 8, 0))
    after = slots_between(["09:30"], "America/New_York", utc(2026, 3, 8, 0), utc(2026, 3, 9, 0))
    assert before == [utc(2026, 3, 7, 14, 30)]  # EST, UTC-5
    assert after == [utc(2026, 3, 8, 13, 30)]  # EDT, UTC-4


def test_dst_fall_back_ambiguous_slot_runs_once_at_first_occurrence():
    # 2026-11-01 01:30 happens twice in New York (05:30Z EDT and 06:30Z EST): one slot only.
    got = slots_between(["01:30"], "America/New_York", utc(2026, 11, 1, 0), utc(2026, 11, 2, 0))
    assert got == [utc(2026, 11, 1, 5, 30)]


def test_dst_fall_back_day_has_one_slot_per_configured_time():
    got = slots_between(["01:30", "09:30"], "America/New_York", utc(2026, 11, 1, 0), utc(2026, 11, 2, 0))
    assert got == [utc(2026, 11, 1, 5, 30), utc(2026, 11, 1, 14, 30)]


def test_slots_are_sorted_and_deduplicated():
    got = slots_between(["21:30", "09:30", "09:30"], "UTC", utc(2026, 1, 1), utc(2026, 1, 2))
    assert got == [utc(2026, 1, 1, 9, 30), utc(2026, 1, 1, 21, 30)]


def test_next_slot_after_rolls_to_next_day_in_the_timezone():
    now = utc(2026, 12, 9, 17, 31)  # just after the last Dubai slot of the day
    assert next_slot_after(["09:30", "21:30"], "Asia/Dubai", now) == utc(2026, 12, 10, 5, 30)


def test_next_slot_after_is_strictly_after():
    now = utc(2026, 12, 9, 5, 30)
    assert next_slot_after(["09:30"], "Asia/Dubai", now) == utc(2026, 12, 10, 5, 30)


def test_next_slot_after_crosses_a_dst_change():
    now = utc(2026, 3, 8, 13, 31)  # after 09:30 EDT on the jump day
    assert next_slot_after(["09:30"], "America/New_York", now) == utc(2026, 3, 9, 13, 30)


def test_unknown_timezone_is_rejected():
    with pytest.raises(ValueError):
        next_slot_after(["09:30"], "Mars/Olympus", utc(2026, 1, 1))


def test_bad_slot_time_is_rejected():
    with pytest.raises(ValueError):
        slots_between(["25:00"], "UTC", utc(2026, 1, 1), utc(2026, 1, 2))


def test_naive_datetimes_are_rejected():
    with pytest.raises(ValueError):
        slots_between(["09:30"], "UTC", datetime(2026, 1, 1), utc(2026, 1, 2))
