"""Import a generated seed document (seeds/<region>/<version>/sources.json) into the `sources` table.

Rules: idempotent (keyed by `seed_id`); the user's choices win (a row with `user_modified = 1` keeps its
`enabled` flag and its `config`, except that a row without a provider, which nobody could scan, takes the seed's new
provider and config). A source the app switched off itself (`fail_count` at the limit, not `user_modified`) stays off until
the seed corrects its entry; then it starts afresh. Health columns written by a scan (`scrape_status`, `status_reason`,
`last_ok_at`, `fail_count`) are otherwise never overwritten; seed rows that disappear from a newer seed are marked `retired` and disabled, never deleted;
custom sources and other regions are never touched. The whole import is one transaction and every row
is validated before the first write.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, get_args

from contracts.models import SourceReason
from jhp.sources.health import AUTO_DISABLE_AFTER

SEED_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,119}$")
PROVIDER = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
VERSION = re.compile(r"^\d{4}-\d{2}-\d{2}$")
REGION = re.compile(r"^[a-z]{2,10}$")
KINDS = frozenset({"ats_api", "careers_page", "rss", "json_api"})
ROW_KEYS = frozenset({
    "seed_id", "seed_version", "scope", "region", "name", "sector", "tier", "is_agency", "kind", "provider", "config", "evidence",
    "scrape_status", "verified_on", "enabled", "user_modified", "retired", "last_ok_at", "fail_count", "job_family",
    "status_reason",
})
REASONS = frozenset(get_args(SourceReason))
DESCRIPTIVE = ("seed_version", "name", "sector", "tier", "is_agency", "evidence", "verified_on")
SEED_OWNED = ("kind", "provider", "config", "enabled")


class Connection(Protocol):
    def execute(self, sql: str, params: Any = ...) -> Any: ...
    def commit(self) -> None: ...
    def rollback(self) -> None: ...


@dataclass(frozen=True)
class ImportResult:
    inserted: int
    updated: int
    unchanged: int
    retired: int
    reactivated: int


def load_seed_file(path: Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _validate(doc: Any) -> tuple[str, str, list[dict[str, Any]]]:
    if not isinstance(doc, dict) or not isinstance(doc.get("sources"), list):
        raise ValueError("seed document needs a `sources` list")
    version, region = doc.get("seed_version"), doc.get("region")
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise ValueError("seed_version must be YYYY-MM-DD")
    if not isinstance(region, str) or not REGION.fullmatch(region):
        raise ValueError("region must be a short lowercase code")
    seen: set[str] = set()
    for row in doc["sources"]:
        if not isinstance(row, dict) or set(row) != ROW_KEYS:
            raise ValueError("seed row has unknown or missing fields")
        sid = row.get("seed_id")
        if not isinstance(sid, str) or not SEED_ID.fullmatch(sid) or sid in seen:
            raise ValueError(f"bad or repeated seed_id {sid!r}")
        seen.add(sid)
        if row.get("scope") != "seed" or row.get("region") != region or row.get("seed_version") != version:
            raise ValueError(f"{sid}: scope/region/version do not match the document")
        if row.get("kind") not in KINDS:
            raise ValueError(f"{sid}: kind {row.get('kind')!r} is not importable")
        provider = row.get("provider")
        if provider is not None and not (isinstance(provider, str) and PROVIDER.fullmatch(provider)):
            raise ValueError(f"{sid}: bad provider")
        name = row.get("name")
        if not isinstance(name, str) or not 1 <= len(name) <= 200:
            raise ValueError(f"{sid}: name is required (max 200 chars)")
        if row.get("status_reason") is not None and row["status_reason"] not in REASONS:
            raise ValueError(f"{sid}: unknown status_reason")
        tier = row.get("tier")
        if tier is not None and not (isinstance(tier, int) and 0 <= tier <= 4):
            raise ValueError(f"{sid}: tier must be 0-4")
        config = row.get("config")
        if not isinstance(config, dict) or not isinstance(config.get("entry"), dict) or set(config) - {"entry", "location_policy"}:
            raise ValueError(f"{sid}: config must be {{entry: mapping, location_policy}}")
    return version, region, doc["sources"]


def _bool(value: Any) -> int:
    return 1 if value else 0


def _wanted_owned(current: tuple[Any, ...], seed: tuple[Any, ...], *, user_modified: bool, fails: int) -> tuple[Any, ...]:
    """(kind, provider, config, enabled) after the import."""
    enabled = current[3]
    if user_modified:
        return (*seed[:3], enabled) if current[1] is None and seed[1] is not None else current
    switched_off_by_app = not enabled and fails >= AUTO_DISABLE_AFTER
    if switched_off_by_app and seed[3] and seed[:3] == current[:3]:
        return current
    return seed


def import_seed(conn: Connection, doc: Any, log: Callable[[str], None] = lambda _m: None) -> ImportResult:
    version, region, rows = _validate(doc)
    inserted = updated = unchanged = reactivated = 0
    try:
        for row in rows:
            sid = row["seed_id"]
            config = json.dumps(row["config"], sort_keys=True, separators=(",", ":"))
            if row["provider"] is None:
                log(f"seed {sid}: no provider, imported disabled")
            existing = conn.execute(
                "SELECT seed_version, name, sector, tier, is_agency, evidence, verified_on, kind, provider, config, enabled, user_modified, retired, "
                "scrape_status, status_reason, last_ok_at, fail_count "
                "FROM sources WHERE seed_id = ?", (sid,),
            ).fetchone()
            if existing is None:
                conn.execute(
                    "INSERT INTO sources(seed_id, seed_version, scope, region, name, sector, tier, is_agency, kind, provider, config, evidence, "
                    "scrape_status, verified_on, enabled, user_modified, retired, fail_count, job_family, status_reason) "
                    "VALUES (?, ?, 'seed', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0, ?, ?)",
                    (sid, version, region, row["name"], row["sector"], row["tier"], _bool(row["is_agency"]), row["kind"], row["provider"], config,
                     row["evidence"], row["scrape_status"], row["verified_on"], _bool(row["enabled"]), row["job_family"],
                     row["status_reason"]),
                )
                inserted += 1
                continue
            (old_version, name, sector, tier, agency, evidence, verified, kind, provider, old_config, enabled, user_modified, retired,
             old_status, old_reason, last_ok_at, fails) = existing
            wanted_descriptive = (version, row["name"], row["sector"], row["tier"], _bool(row["is_agency"]), row["evidence"], row["verified_on"])
            current_descriptive = (old_version, name, sector, tier, agency, evidence, verified)
            seed_owned = (row["kind"], row["provider"], config, _bool(row["enabled"]))
            current_owned = (kind, provider, old_config, enabled)
            wanted_owned = _wanted_owned(current_owned, seed_owned, user_modified=bool(user_modified), fails=fails or 0)
            starts_afresh = wanted_owned[:3] != current_owned[:3]
            never_scanned = last_ok_at is None and not fails
            kept_off_by_seed = not row["enabled"] and not wanted_owned[3] and not user_modified
            health = (old_status, old_reason, fails)
            if starts_afresh or never_scanned or kept_off_by_seed:
                health = (row["scrape_status"], row["status_reason"], 0)
            if (wanted_descriptive, wanted_owned, health) == (current_descriptive, current_owned, (old_status, old_reason, fails)) and not retired:
                unchanged += 1
                continue
            conn.execute(
                "UPDATE sources SET seed_version = ?, name = ?, sector = ?, tier = ?, is_agency = ?, evidence = ?, verified_on = ?, "
                "kind = ?, provider = ?, config = ?, enabled = ?, scrape_status = ?, status_reason = ?, fail_count = ?, retired = 0 WHERE seed_id = ?",
                (*wanted_descriptive, *wanted_owned, *health, sid),
            )
            if starts_afresh:
                conn.execute("UPDATE sources SET next_retry_at = NULL WHERE seed_id = ?", (sid,))
            if retired:
                reactivated += 1
            updated += 1
        stale = conn.execute(
            "SELECT seed_id FROM sources WHERE scope = 'seed' AND region = ? AND retired = 0 AND seed_id IS NOT NULL", (region,),
        ).fetchall()
        current = {row["seed_id"] for row in rows}
        gone = [r[0] for r in stale if r[0] not in current]
        for sid in gone:
            conn.execute("UPDATE sources SET retired = 1, enabled = 0 WHERE seed_id = ?", (sid,))
            log(f"seed {sid}: no longer in the seed, retired")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return ImportResult(inserted=inserted, updated=updated, unchanged=unchanged, retired=len(gone), reactivated=reactivated)
