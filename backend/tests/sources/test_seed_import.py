"""Seed import into the `sources` table (schema.sql applied by the sqlite_db fixture; nothing is stored in the repo)."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from jhp.sources.seed_import import ImportResult, import_seed, load_seed_file

SEEDS = Path(__file__).resolve().parents[3] / "seeds" / "uae" / "2026-12-26" / "sources.json"


def _row(seed_id: str, **over: Any) -> dict[str, Any]:
    base = {
        "seed_id": seed_id, "seed_version": "2026-12-08", "scope": "seed", "region": "uae", "name": seed_id.title(), "sector": "finance",
        "tier": 2, "is_agency": False, "kind": "ats_api", "provider": "greenhouse", "config": {"entry": {"name": seed_id, "slug": seed_id}, "location_policy": "standard"},
        "evidence": "https://jobs.example.com", "scrape_status": "reachable", "verified_on": "2026-12-08", "enabled": True,
        "user_modified": False, "retired": False, "last_ok_at": None, "fail_count": 0, "job_family": None,
        "status_reason": None,
    }
    return {**base, **over}


def _doc(*rows: dict[str, Any], version: str = "2026-12-08") -> dict[str, Any]:
    return {"seed_version": version, "region": "uae", "sources": list(rows)}


def _all(db: Any) -> dict[str, dict[str, Any]]:
    db.row_factory = __import__("sqlite3").Row
    return {r["seed_id"]: dict(r) for r in db.execute("SELECT * FROM sources")}


def test_shipped_seed_imports_all_241_idempotently(sqlite_db: Any) -> None:
    doc = load_seed_file(SEEDS)
    first = import_seed(sqlite_db, doc)
    assert first == ImportResult(inserted=241, updated=0, unchanged=0, retired=0, reactivated=0)
    assert sqlite_db.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 241
    second = import_seed(sqlite_db, doc)
    assert second == ImportResult(inserted=0, updated=0, unchanged=241, retired=0, reactivated=0)
    rows = _all(sqlite_db)
    enabled = sum(1 for r in rows.values() if r["enabled"])
    assert 100 < enabled < 241
    entry = json.loads(rows["abu-dhabi-investment-council-adic"]["config"])["entry"]
    assert entry["slug"] == "abu-dhabi-investment-council" and entry["name"]


def test_user_choices_survive_a_reimport(sqlite_db: Any) -> None:
    import_seed(sqlite_db, _doc(_row("acme"), _row("beta")))
    sqlite_db.execute("UPDATE sources SET enabled = 0, user_modified = 1 WHERE seed_id = 'acme'")
    sqlite_db.execute("UPDATE sources SET fail_count = 4, last_ok_at = '2026-12-09T09:00:00Z', scrape_status = 'server' WHERE seed_id = 'beta'")
    newer = _doc(_row("acme", enabled=True, name="Acme Renamed", evidence="https://new.example.com"), _row("beta", sector="telecom"), version="2026-12-20")
    newer["sources"] = [{**r, "seed_version": "2026-12-20"} for r in newer["sources"]]
    result = import_seed(sqlite_db, newer)
    assert result.updated == 2 and result.inserted == 0
    rows = _all(sqlite_db)
    assert rows["acme"]["enabled"] == 0 and rows["acme"]["user_modified"] == 1, "the user's switch wins"
    assert rows["acme"]["name"] == "Acme Renamed" and rows["acme"]["evidence"] == "https://new.example.com"
    assert rows["beta"]["fail_count"] == 4 and rows["beta"]["last_ok_at"] == "2026-12-09T09:00:00Z" and rows["beta"]["scrape_status"] == "server"
    assert rows["beta"]["sector"] == "telecom" and rows["beta"]["seed_version"] == "2026-12-20"


def test_a_user_edited_config_is_not_overwritten(sqlite_db: Any) -> None:
    import_seed(sqlite_db, _doc(_row("acme")))
    mine = json.dumps({"entry": {"name": "acme", "slug": "my-own-slug"}, "location_policy": "standard"})
    sqlite_db.execute("UPDATE sources SET config = ?, user_modified = 1 WHERE seed_id = 'acme'", (mine,))
    import_seed(sqlite_db, _doc(_row("acme", config={"entry": {"slug": "seed-slug"}, "location_policy": "standard"})))
    assert json.loads(_all(sqlite_db)["acme"]["config"])["entry"]["slug"] == "my-own-slug"


def test_retired_rows_are_marked_never_deleted_and_come_back(sqlite_db: Any) -> None:
    import_seed(sqlite_db, _doc(_row("acme"), _row("beta")))
    result = import_seed(sqlite_db, _doc(_row("acme")))
    assert result.retired == 1
    beta = _all(sqlite_db)["beta"]
    assert beta["retired"] == 1 and beta["enabled"] == 0
    back = import_seed(sqlite_db, _doc(_row("acme"), _row("beta")))
    assert back.reactivated == 1
    assert _all(sqlite_db)["beta"]["retired"] == 0


def test_custom_and_other_region_sources_are_never_retired(sqlite_db: Any) -> None:
    import_seed(sqlite_db, _doc(_row("acme")))
    sqlite_db.execute("INSERT INTO sources(seed_id, scope, region, name, kind, config) VALUES (NULL, 'custom', NULL, 'Mine', 'ats_api', '{}')")
    sqlite_db.execute("INSERT INTO sources(seed_id, seed_version, scope, region, name, kind, config) VALUES ('sg-co', '2026-01-01', 'seed', 'sg', 'Sg Co', 'ats_api', '{}')")
    import_seed(sqlite_db, _doc())
    rows = {r[0]: r[1] for r in sqlite_db.execute("SELECT name, retired FROM sources")}
    assert rows == {"Acme": 1, "Mine": 0, "Sg Co": 0}


def test_unknown_ats_rows_import_disabled_and_are_logged(sqlite_db: Any) -> None:
    messages: list[str] = []
    row = _row("mystery", provider=None, kind="careers_page", enabled=False, config={"entry": {"name": "mystery", "careers_url": "https://m.example.com/"}, "location_policy": "standard"})
    import_seed(sqlite_db, _doc(row), log=messages.append)
    assert _all(sqlite_db)["mystery"]["enabled"] == 0
    assert any("mystery" in m and "no provider" in m for m in messages)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.update(seed_id="Bad Id"),
        lambda r: r.update(scope="custom"),
        lambda r: r.update(kind="gmail"),
        lambda r: r.update(provider="Bad Provider!"),
        lambda r: r.update(tier=9),
        lambda r: r.update(name=""),
        lambda r: r.update(unexpected=1),
        lambda r: r.pop("config"),
        lambda r: r.pop("enabled"),
        lambda r: r.pop("provider"),
        lambda r: r["config"].update(entry="not a mapping"),
    ],
)
def test_malformed_rows_are_rejected_before_any_write(sqlite_db: Any, mutate: Any) -> None:
    good, bad = _row("good"), _row("bad")
    mutate(bad)
    with pytest.raises(ValueError):
        import_seed(sqlite_db, _doc(good, bad))
    assert sqlite_db.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 0


def test_an_unversioned_or_mismatched_doc_is_rejected(sqlite_db: Any) -> None:
    doc = _doc(_row("acme"))
    for broken in ({**doc, "seed_version": "latest"}, {**doc, "region": "UAE!"}, {"sources": []}, {**copy.deepcopy(doc), "sources": "x"}):
        with pytest.raises(ValueError):
            import_seed(sqlite_db, broken)


OTHER = {"entry": {"name": "acme", "slug": "acme-new"}, "location_policy": "standard"}


def _set(db: Any, seed_id: str, **values: Any) -> None:
    db.execute(f"UPDATE sources SET {', '.join(f'{k} = ?' for k in values)} WHERE seed_id = ?", (*values.values(), seed_id))


def test_a_source_the_app_switched_off_stays_off_until_the_seed_corrects_it(sqlite_db: Any) -> None:
    import_seed(sqlite_db, _doc(_row("acme")))
    off = dict(enabled=0, fail_count=5, scrape_status="slug_gone", status_reason="auto_disabled")
    _set(sqlite_db, "acme", **off)
    assert import_seed(sqlite_db, _doc(_row("acme"))).unchanged == 1
    import_seed(sqlite_db, _doc(_row("acme", evidence="https://new.example.com")))
    got = _all(sqlite_db)["acme"]
    assert {k: got[k] for k in off} == off and got["evidence"] == "https://new.example.com"
    import_seed(sqlite_db, _doc(_row("acme", config=OTHER)))
    got = _all(sqlite_db)["acme"]
    assert (got["enabled"], got["fail_count"], got["scrape_status"], got["status_reason"]) == (1, 0, "reachable", None)
    assert json.loads(got["config"]) == OTHER


def test_a_corrected_entry_is_tried_at_once_even_if_the_old_one_was_waiting_for_a_retry(sqlite_db: Any) -> None:
    import_seed(sqlite_db, _doc(_row("acme")))
    _set(sqlite_db, "acme", fail_count=7, scrape_status="timeout", status_reason="retry_scheduled", next_retry_at="2099-01-01T00:00:00Z")
    import_seed(sqlite_db, _doc(_row("acme", config=OTHER)))
    got = _all(sqlite_db)["acme"]
    assert (got["enabled"], got["fail_count"], got["next_retry_at"], got["status_reason"]) == (1, 0, None, None)


@pytest.mark.parametrize("enabled", [0, 1])
def test_a_source_without_an_adapter_gets_one_and_the_users_switch_still_wins(sqlite_db: Any, enabled: int) -> None:
    old = {"entry": {"name": "acme", "careers_url": "https://jobs.example.com/"}, "location_policy": "standard"}
    import_seed(sqlite_db, _doc(_row("acme", provider=None, kind="careers_page", enabled=False, config=old, status_reason="no_adapter")))
    _set(sqlite_db, "acme", enabled=enabled, user_modified=1)
    import_seed(sqlite_db, _doc(_row("acme", config=OTHER)))
    got = _all(sqlite_db)["acme"]
    assert (got["provider"], got["enabled"], got["user_modified"], got["status_reason"]) == ("greenhouse", enabled, 1, None)


def test_the_seeds_reason_reaches_a_source_that_was_never_scanned_but_not_a_scanned_one(sqlite_db: Any) -> None:
    import_seed(sqlite_db, _doc(_row("acme"), _row("beta")))
    _set(sqlite_db, "beta", last_ok_at="2026-12-09T09:00:00Z", scrape_status="empty", status_reason="no_openings")
    changed = dict(scrape_status=None, status_reason="js_rendered")
    import_seed(sqlite_db, _doc(_row("acme", **changed), _row("beta", **changed)))
    rows = _all(sqlite_db)
    assert (rows["acme"]["scrape_status"], rows["acme"]["status_reason"]) == (None, "js_rendered")
    assert (rows["beta"]["scrape_status"], rows["beta"]["status_reason"]) == ("empty", "no_openings")


def test_an_unknown_reason_is_rejected(sqlite_db: Any) -> None:
    with pytest.raises(ValueError, match="status_reason"):
        import_seed(sqlite_db, _doc(_row("acme", status_reason="because")))


def test_a_source_the_seed_switches_off_says_why_instead_of_its_last_scan(sqlite_db: Any) -> None:
    import_seed(sqlite_db, _doc(_row("acme"), _row("mine")))
    for seed_id, chosen in (("acme", 0), ("mine", 1)):
        _set(sqlite_db, seed_id, last_ok_at="2026-12-26T07:00:00Z", scrape_status="reachable", user_modified=chosen)
    off = dict(enabled=False, scrape_status=None, status_reason="robots_disallowed")
    import_seed(sqlite_db, _doc(_row("acme", **off), _row("mine", **off)))
    rows = _all(sqlite_db)
    assert [rows["acme"][k] for k in ("enabled", "scrape_status", "status_reason")] == [0, None, "robots_disallowed"]
    assert [rows["mine"][k] for k in ("enabled", "scrape_status", "status_reason")] == [1, "reachable", None], "the user switched it on"
