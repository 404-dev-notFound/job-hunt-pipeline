from datetime import datetime, timedelta, timezone

import pytest

from contracts import tables

UTC = timezone.utc


class FakeClock:
    """Injected Clock: tests move time explicitly."""

    def __init__(self, start: datetime | None = None) -> None:
        self.current = start or datetime(2026, 12, 9, 6, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self.current

    def advance(self, **kwargs) -> datetime:
        self.current = self.current + timedelta(**kwargs)
        return self.current

    def set(self, value: datetime) -> None:
        self.current = value


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def engine(tmp_path):
    eng = tables.create_test_engine(tmp_path / "app.sqlite")
    yield eng
    eng.dispose()
