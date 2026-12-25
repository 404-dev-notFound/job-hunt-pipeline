"""Source health rules and user edits (WP11 wiring of the scan step)."""
import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import insert, select

from contracts import tables
from contracts.api_models import SourceCustom
from jhp.sources.store import AUTO_DISABLE_AFTER, SourceNotFound, SourcesStore, TooManySources

NOW = datetime(2026, 12, 23, 6, 0, tzinfo=UTC)


def add(engine, **over):
    row = dict(scope="seed", seed_id=f"s{over.get('name', 'x')}", name="Acme", kind="ats_api", provider="greenhouse", tier=2,
               config=json.dumps({"entry": {"slug": "acme"}, "location_policy": "standard"}), enabled=1, user_modified=0,
               retired=0, fail_count=0)
    row.update(over)
    with engine.begin() as conn:
        return conn.execute(insert(tables.sources).values(**row)).inserted_primary_key[0]


@pytest.fixture
def store(engine):
    return SourcesStore(engine, now=lambda: NOW)


def row(engine, source_id):
    with engine.connect() as conn:
        return conn.execute(select(tables.sources).where(tables.sources.c.id == source_id)).one()


@pytest.mark.parametrize("status", ["reachable", "empty", "partial", "unverified_zero"])
def test_a_healthy_result_stamps_last_ok_and_forgives_the_streak(engine, store, status):
    sid = add(engine, fail_count=3)
    store.record_result(sid, status)
    got = row(engine, sid)
    assert got.fail_count == 0 and got.last_ok_at == "2026-12-23T06:00:00Z" and got.scrape_status == status


def test_rate_limited_never_counts_as_a_failure_and_never_resets_one(engine, store):
    sid = add(engine, fail_count=2)
    for _ in range(AUTO_DISABLE_AFTER + 3):
        outcome = store.record_result(sid, "rate_limited")
        assert outcome.fail_count == 2 and not outcome.auto_disabled
    got = row(engine, sid)
    assert got.fail_count == 2 and got.enabled == 1 and got.scrape_status == "rate_limited" and got.last_ok_at is None


@pytest.mark.parametrize("status", ["network", "slug_gone", "server", "blocked", "robots_disallowed", "timeout", "auth"])
def test_consecutive_failures_disable_the_source_and_record_why(engine, store, status):
    sid = add(engine)
    for n in range(1, AUTO_DISABLE_AFTER):
        assert store.record_result(sid, status).fail_count == n and row(engine, sid).enabled == 1
    last = store.record_result(sid, status)
    assert last.auto_disabled and last.fail_count == AUTO_DISABLE_AFTER
    assert row(engine, sid).enabled == 0
    with engine.connect() as conn:
        event = conn.execute(select(tables.event_log).where(tables.event_log.c.action == "source.auto_disabled")).one()
    assert json.loads(event.meta) == {"status": status, "fail_count": AUTO_DISABLE_AFTER} and event.object_id == str(sid)


def test_a_success_in_between_restarts_the_count(engine, store):
    sid = add(engine)
    for _ in range(AUTO_DISABLE_AFTER - 1):
        store.record_result(sid, "network")
    store.record_result(sid, "reachable")
    for _ in range(AUTO_DISABLE_AFTER - 1):
        store.record_result(sid, "network")
    assert row(engine, sid).enabled == 1


def test_an_unknown_source_is_ignored(store):
    assert store.record_result(999, "network") is None


def test_enabling_is_a_user_choice_that_forgives_failures_and_skips_retired_rows(engine, store):
    a, b, gone = add(engine, name="a", enabled=0, fail_count=5), add(engine, name="b"), add(engine, name="g", retired=1, enabled=0)
    assert store.set_enabled([a, b, gone, 4040], True) == 2
    assert (row(engine, a).enabled, row(engine, a).fail_count, row(engine, a).user_modified) == (1, 0, 1)
    assert row(engine, gone).enabled == 0
    assert store.set_enabled([b], False) == 1 and row(engine, b).enabled == 0


def test_scannable_lists_enabled_non_retired_sources_with_a_provider_in_tier_order(engine, store):
    add(engine, name="t3", tier=3)
    add(engine, name="t1", tier=1)
    add(engine, name="off", enabled=0)
    add(engine, name="retired", retired=1)
    add(engine, name="noprov", provider=None)
    assert [s.entry for s in store.scannable()] == [{"slug": "acme"}] * 2
    assert len(store.scannable()) == 2


def test_custom_sources_are_user_owned_enabled_and_capped(engine, store):
    made = store.add_custom(SourceCustom(name="My board", kind="ats_api", provider="greenhouse", entry={"slug": "mine"}))
    assert made.scope == "custom" and made.enabled and made.user_modified and made.config.entry == {"slug": "mine"}
    with engine.begin() as conn:
        for n in range(199):
            conn.execute(insert(tables.sources).values(scope="custom", name=f"c{n}", kind="rss", provider="rss", config="{}"))
    with pytest.raises(TooManySources):
        store.add_custom(SourceCustom(name="One more", kind="rss", provider="rss", entry={"url": "https://feeds.example.com/x.xml"}))
    with pytest.raises(SourceNotFound):
        store.get(123456)


def test_health_mirrors_the_rows(engine, store):
    sid = add(engine, fail_count=2, scrape_status="timeout", enabled=0, retired=0)
    [health] = [h for h in store.health() if h.source_id == sid]
    assert (health.status, health.fail_count, health.enabled, health.last_ok_at) == ("timeout", 2, False, None)


def test_scan_cycles_record_the_outcome(engine, store):
    cycle = store.start_cycle(4, 3)
    store.finish_cycle(cycle, 2, [{"source_id": "7", "status": "network"}], 5)
    with engine.connect() as conn:
        got = conn.execute(select(tables.scan_cycles)).one()
    assert (got.run_id, got.sources_total, got.sources_ok, got.postings_new) == (4, 3, 2, 5) and got.finished_at


def test_the_failure_limit_is_five():
    """Pinned as a number: users are told "5 failures in a row", and every other test uses the constant."""
    assert AUTO_DISABLE_AFTER == 5
