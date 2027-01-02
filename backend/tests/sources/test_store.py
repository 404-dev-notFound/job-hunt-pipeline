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


def test_legacy_recipe_is_manual_but_user_edits_survive(engine, store):
    old = {"name": "Virgin Mobile UAE (Beyond ONE)", "slug": "beyondone"}
    sid = add(engine, seed_id="virgin-mobile-uae-beyond-one", user_modified=1, config=json.dumps({"entry": old}))
    assert not store.get(sid).enabled and store.get(sid).provider is None and not store.scannable()
    with engine.begin() as conn:
        conn.execute(tables.sources.update().where(tables.sources.c.id == sid).values(config=json.dumps({"entry": {**old, "slug": "changed"}})))
    assert store.scannable()[0].entry["slug"] == "changed"


def test_robots_pause_and_throttled_partial_cooldown(engine, store):
    denied = add(engine, name="denied")
    slow = add(engine, name="slow")
    unreadable = add(engine, name="unreadable")
    store.record_result(denied, "robots_disallowed")
    store.record_result(slow, "partial", 32, rate_limited=True)
    store.record_result(unreadable, "network", robots_unreadable=True)
    assert not store.scannable() and not store.get(denied).enabled
    assert store.get(slow).status_reason == "rate_limited" and store.get(slow).next_retry_at > NOW
    assert store.get(unreadable).next_retry_at > NOW


def test_rate_limited_never_counts_as_a_failure_and_never_resets_one(engine, store):
    sid = add(engine, fail_count=2)
    for _ in range(AUTO_DISABLE_AFTER + 3):
        outcome = store.record_result(sid, "rate_limited")
        assert outcome.fail_count == 2 and not outcome.auto_disabled
    got = row(engine, sid)
    assert got.fail_count == 2 and got.enabled == 1 and got.scrape_status == "rate_limited" and got.last_ok_at is None


@pytest.mark.parametrize("status", ["slug_gone", "robots_disallowed", "auth"])
def test_consecutive_permanent_failures_disable_the_source_and_record_why(engine, store, status):
    sid = add(engine)
    for n in range(1, AUTO_DISABLE_AFTER):
        assert store.record_result(sid, status).fail_count == n and row(engine, sid).enabled == 1
    last = store.record_result(sid, status)
    assert last.auto_disabled and last.fail_count == AUTO_DISABLE_AFTER
    got = row(engine, sid)
    assert (got.enabled, got.user_modified) == (0, 0), "switched off by the app, which is not a choice of the user"
    assert got.status_reason == ("robots_disallowed" if status == "robots_disallowed" else "auto_disabled") and got.next_retry_at is None
    with engine.connect() as conn:
        event = conn.execute(select(tables.event_log).where(tables.event_log.c.action == "source.auto_disabled")).one()
    assert json.loads(event.meta) == {"status": status, "fail_count": AUTO_DISABLE_AFTER} and event.object_id == str(sid)


@pytest.mark.parametrize("status", ["network", "timeout", "server", "blocked"])
def test_a_passing_failure_never_disables_but_is_retried_less_and_less_often(engine, status):
    clock = [NOW]
    store = SourcesStore(engine, now=lambda: clock[0])
    sid = add(engine)
    waits = []
    for n in range(1, 13):
        outcome = store.record_result(sid, status)
        got = row(engine, sid)
        assert (outcome.fail_count, outcome.auto_disabled, got.enabled) == (n, False, 1)
        if got.next_retry_at:
            until = datetime.fromisoformat(got.next_retry_at)
            waits.append(int((until - clock[0]).total_seconds() // 3600))
            assert store.scannable() == [] and got.status_reason == "retry_scheduled"
            clock[0] = until
        assert [s.source_id for s in store.scannable()] == [sid]
    assert waits == [6, 12, 24, 48, 72, 72, 72, 72]
    store.record_result(sid, "reachable", 3)
    got = row(engine, sid)
    assert (got.fail_count, got.next_retry_at, got.status_reason, got.scrape_status) == (0, None, None, "reachable")


def test_a_failure_during_an_outage_changes_nothing(engine, store):
    sid = add(engine, fail_count=4, scrape_status="reachable")
    outcome = store.record_result(sid, "slug_gone", counted=False)
    got = row(engine, sid)
    assert (outcome.fail_count, outcome.auto_disabled) == (4, False)
    assert (got.fail_count, got.enabled, got.scrape_status) == (4, 1, "reachable")


@pytest.mark.parametrize(("status", "count", "reason"), [
    ("reachable", 4, None), ("reachable", 0, "no_recent_postings"), ("empty", 0, "no_openings"), ("partial", 30, "more_than_read"),
    ("rate_limited", 0, "rate_limited")])
def test_a_result_says_why_a_source_brought_nothing_or_not_everything(engine, store, status, count, reason):
    sid = add(engine, status_reason="retry_scheduled")
    store.record_result(sid, status, count)
    assert store.get(sid).status_reason == reason and store.health()[0].reason == reason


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


def test_switching_off_clears_the_streak_so_it_never_looks_like_an_automatic_switch_off(engine, store):
    sid = add(engine, fail_count=7, next_retry_at="2027-01-01T00:00:00Z")
    store.set_enabled([sid], False)
    got = row(engine, sid)
    assert (got.enabled, got.user_modified, got.fail_count, got.next_retry_at) == (0, 1, 0, None)


def test_selecting_a_source_that_is_already_on_does_not_cut_it_off_from_seed_fixes(engine, store):
    sid = add(engine, fail_count=6, next_retry_at="2027-01-01T00:00:00Z")
    assert store.set_enabled([sid], True) == 1
    got = row(engine, sid)
    assert (got.enabled, got.user_modified, got.fail_count, got.next_retry_at) == (1, 0, 0, None)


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
