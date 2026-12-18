"""Schedule slot arithmetic in the user's timezone (DST-safe, pure, no I/O).

A slot is a wall-clock time ("09:30") in an IANA zone. Rules for the two DST edge cases:
- spring forward: a time inside the skipped hour is read with the offset before the jump, so it
  lands on the first valid instant after the gap; two slots that collapse to one instant run once;
- fall back: an ambiguous time is read at its first occurrence, so it runs once, not twice.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_SLOT = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
UTC = timezone.utc


def parse_slot_times(slot_times: Iterable[str]) -> list[time]:
    parsed: set[time] = set()
    for text in slot_times:
        match = _SLOT.match(text.strip())
        if not match:
            raise ValueError(f"slot time must be HH:MM, got {text!r}")
        parsed.add(time(int(match.group(1)), int(match.group(2))))
    return sorted(parsed)


def zone_for(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise ValueError(f"unknown timezone {name!r}") from exc


def _require_aware(value: datetime, label: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{label} must be timezone-aware")
    return value.astimezone(UTC)


def _slots_on(day: date, times: list[time], zone: ZoneInfo) -> list[datetime]:
    return [datetime.combine(day, t, tzinfo=zone).astimezone(UTC) for t in times]


def slots_between(slot_times: Iterable[str], tz: str, after: datetime, until: datetime) -> list[datetime]:
    """UTC slot instants in the half-open interval (after, until], sorted, one per distinct instant."""
    times = parse_slot_times(slot_times)
    zone = zone_for(tz)
    start, end = _require_aware(after, "after"), _require_aware(until, "until")
    found: set[datetime] = set()
    day = start.astimezone(zone).date() - timedelta(days=1)
    last = end.astimezone(zone).date() + timedelta(days=1)
    while day <= last:
        found.update(s for s in _slots_on(day, times, zone) if start < s <= end)
        day += timedelta(days=1)
    return sorted(found)


def next_slot_after(slot_times: Iterable[str], tz: str, now: datetime) -> datetime:
    """The first slot strictly after `now` (UTC). Looks at most a week ahead, which always contains one."""
    after = _require_aware(now, "now")
    found = slots_between(slot_times, tz, after, after + timedelta(days=8))
    if not found:
        raise ValueError("no slot found in the next 8 days")
    return found[0]
