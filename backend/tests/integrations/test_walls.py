from __future__ import annotations

from datetime import datetime, timezone

import pytest

from contracts import tables
from contracts.models import IngestEvent
from jhp.integrations.walls import WALLS_BEFORE_PAUSE, WallLog

from .conftest import table_rows


def _event(source="linkedin", wall="login", url="https://www.linkedin.com/jobs/view/1/?trk=abc#frag", evidence="Sign in"):
    return IngestEvent(type="wall", source=source, wall=wall, url=url, at=datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc),
                       evidence=evidence)


@pytest.fixture
def walls(engine, clock):
    return WallLog(engine, clock)


def test_record_stores_event_without_query_or_fragment(walls, engine):
    walls.record(_event())
    row = table_rows(engine, tables.source_events)[0]
    assert (row["source"], row["type"], row["wall"]) == ("linkedin", "wall", "login")
    assert row["url"] == "https://www.linkedin.com/jobs/view/1/" and row["evidence"] == "Sign in"


def test_circuit_breaker_pauses_after_three_walls_in_24h(walls, clock):
    assert not walls.is_paused("linkedin")
    for _ in range(WALLS_BEFORE_PAUSE - 1):
        walls.record(_event())
        clock.advance(hours=1)
    assert not walls.is_paused("linkedin")
    walls.record(_event())
    assert walls.is_paused("linkedin") and not walls.is_paused("indeed")


def test_old_walls_age_out_after_24h(walls, clock):
    for _ in range(3):
        walls.record(_event())
    assert walls.is_paused("linkedin")
    clock.advance(hours=24, minutes=1)
    assert not walls.is_paused("linkedin")


def test_walls_are_per_source(walls):
    for source in ("linkedin", "indeed", "wellfound"):
        walls.record(_event(source=source))
    assert not any(walls.is_paused(s) for s in ("linkedin", "indeed", "wellfound"))


def test_reset_re_enables_a_paused_source(walls, clock):
    for _ in range(3):
        walls.record(_event())
    walls.reset("linkedin")
    assert not walls.is_paused("linkedin")
    clock.advance(minutes=1)
    for _ in range(3):
        walls.record(_event())
    assert walls.is_paused("linkedin")


def test_event_log_is_bounded(walls, engine):
    for _ in range(600):
        walls.record(_event())
    assert len(table_rows(engine, tables.source_events)) <= 500
