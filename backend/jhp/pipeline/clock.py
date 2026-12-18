"""Clock port implementation and the UTC text format used by every timestamp column."""
from __future__ import annotations

from datetime import datetime, timezone

UTC = timezone.utc


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


def to_iso(value: datetime) -> str:
    """UTC ISO-8601 with a Z suffix and whole seconds (contract A2: timestamps are UTC ISO text)."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def from_iso(text: str | None) -> datetime | None:
    if not text:
        return None
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
