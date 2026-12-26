"""The repair of switch-offs by older versions, on rows shaped like the ones they left behind."""
import json

import pytest
from sqlalchemy import insert, select, update

from contracts import tables
from jhp.sources.recover import main, recover
from jhp.sources.seeds import import_default_seed
from jhp.sources.store import SourcesStore

S = tables.sources
OFF = dict(enabled=0, user_modified=1, fail_count=5)


def add(engine, name, **over):
    row = dict(scope="seed", seed_id=name, name=name, kind="ats_api", provider="greenhouse", enabled=1, user_modified=0, retired=0,
               fail_count=0, config=json.dumps({"entry": {"slug": name}, "location_policy": "standard"}))
    with engine.begin() as conn:
        return conn.execute(insert(S).values(**{**row, **over})).inserted_primary_key[0]


def event(engine, source_id, status="network", ts="2026-12-26T05:19:05Z", action="source.auto_disabled", meta=None):
    with engine.begin() as conn:
        conn.execute(insert(tables.event_log).values(ts=ts, action=action, object_type="source", object_id=str(source_id),
                                                     meta=json.dumps(meta or {"status": status, "fail_count": 5})))


def state(engine):
    with engine.connect() as conn:
        return {r.name: (r.enabled, r.user_modified, r.fail_count) for r in conn.execute(select(S))}


def test_only_switch_offs_by_the_app_for_a_passing_reason_are_undone_and_only_once(engine):
    for name, status in (("dns", "network"), ("slow", "timeout"), ("wall", "blocked"), ("gone", "slug_gone"), ("robots", "robots_disallowed")):
        event(engine, add(engine, name, scrape_status=status, **OFF), status)
    add(engine, "user-off", enabled=0, user_modified=1)  # PATCH leaves fail_count alone on a healthy source
    add(engine, "user-off-while-failing", enabled=0, user_modified=1, fail_count=3)
    add(engine, "no-event", **OFF)
    event(engine, add(engine, "back-on", enabled=1, user_modified=1, fail_count=0))
    event(engine, add(engine, "on-then-off", enabled=0, user_modified=1, fail_count=0))
    before = state(engine)
    dry = recover(engine, dry_run=True)
    assert state(engine) == before
    done = recover(engine)
    assert done == dry and sorted(done.enabled) == ["dns", "slow", "wall"] and sorted(done.released) == ["gone", "robots"]
    after = state(engine)
    assert after == {**before, "dns": (1, 0, 0), "slow": (1, 0, 0), "wall": (1, 0, 0), "gone": (0, 0, 5), "robots": (0, 0, 5)}
    again = recover(engine)
    assert not again.enabled and not again.released and state(engine) == after


def test_a_later_bulk_off_by_the_user_is_respected_but_an_earlier_one_or_a_bulk_on_is_not_in_the_way(engine):
    first = add(engine, "first", **OFF)
    event(engine, first, ts="2026-12-26T05:19:05Z")
    event(engine, None, ts="2026-12-26T06:00:00+00:00", action="sources.patch", meta={"count": 9, "enabled": False})
    event(engine, None, ts="2026-12-26T09:00:00+00:00", action="sources.patch", meta={"count": 9, "enabled": True})
    event(engine, add(engine, "second", **OFF), ts="2026-12-26T07:00:00Z")
    report = recover(engine)
    assert report.left_alone == ["first"] and report.enabled == ["second"]
    assert state(engine)["first"] == (0, 1, 5)


def test_a_source_only_the_user_can_have_switched_on_keeps_being_the_users(engine):
    event(engine, add(engine, "shipped-off", **OFF))
    event(engine, add(engine, "mine", **{**OFF, "scope": "custom", "seed_id": None}))
    event(engine, add(engine, "mine-gone", **{**OFF, "scope": "custom", "seed_id": None}), "slug_gone")
    recover(engine, {"shipped-off": False})
    assert state(engine) == {"shipped-off": (1, 1, 0), "mine": (1, 1, 0), "mine-gone": (0, 1, 5)}


def test_an_unreadable_event_is_ignored(engine):
    sid = add(engine, "x", **OFF)
    with engine.begin() as conn:
        conn.execute(insert(tables.event_log).values(ts="2026-12-26T05:19:05Z", action="source.auto_disabled", object_id=str(sid), meta="[1]"))
    assert recover(engine).enabled == [] and state(engine)["x"] == (0, 1, 5)


def test_the_next_start_repairs_the_sources_by_itself(engine):
    import_default_seed(engine)
    target = next(s for s in SourcesStore(engine).list() if s.enabled and s.provider)
    with engine.begin() as conn:
        conn.execute(update(S).where(S.c.id == target.id).values(**OFF, scrape_status="timeout"))
    event(engine, target.id, "timeout")
    import_default_seed(engine)
    got = SourcesStore(engine).get(target.id)
    assert got.enabled and not got.user_modified and got.fail_count == 0


def test_the_command_reports_and_a_dry_run_writes_nothing(engine, capsys):
    event(engine, add(engine, "dns", **OFF))
    assert main(["--dry-run"], engine) == 0 and state(engine)["dns"] == (0, 1, 5)
    assert "switched on again: 1 (dns)" in capsys.readouterr().out
    assert main([], engine) == 0 and state(engine)["dns"] == (1, 0, 0)
    assert main(["--force"], engine) == 2


def test_a_missing_seed_does_not_stop_the_repair(engine, tmp_path):
    from jhp.sources.seeds import shipped_enabled

    broken = tmp_path / "sources.json"
    broken.write_text("{}", encoding="utf-8")
    assert shipped_enabled(broken) == {} and shipped_enabled(tmp_path / "none.json") == {}


@pytest.mark.parametrize("meta", [None, "not json"])
def test_meta_that_is_not_an_object_reads_as_empty(meta):
    from jhp.sources.recover import _meta

    assert _meta(meta) == {}
