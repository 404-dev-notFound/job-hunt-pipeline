"""The `sources` table (WP2 owns it): reads for the API, user edits, and the health rules of the scan step.

Import-pure on purpose (SQLAlchemy and contracts only): the api serves the routes, the worker records scan results.
Health rules (pinned by backend/tests/sources/test_store.py):
  * a healthy result (reachable, empty, partial, unverified_zero) stamps last_ok_at and resets fail_count;
  * `rate_limited` is the site telling us to slow down, not a broken source: scrape_status is recorded, fail_count
    is neither raised nor reset;
  * any other result raises fail_count; at AUTO_DISABLE_AFTER consecutive failures the source is disabled and an
    `event_log` row (`source.auto_disabled`, with the status that tripped it) records why, and the row is marked
    user_modified so the seed import leaves it off. A source the user turns on again starts from fail_count 0.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Engine, insert, select, update

from contracts import tables
from contracts.api_models import Source, SourceCustom, SourceHealth
from contracts.models import ScanSource
from jhp.db.engine import read_connection, write_transaction
from jhp.pipeline.clock import from_iso, to_iso
from jhp.sources.links import careers_url

HEALTHY = frozenset({"reachable", "empty", "partial", "unverified_zero"})
NOT_A_FAILURE = frozenset({"rate_limited"})
AUTO_DISABLE_AFTER = 5
MAX_LIST = 2000
MAX_CUSTOM_SOURCES = 200

S = tables.sources


class SourceNotFound(LookupError):
    pass


class TooManySources(ValueError):
    pass


@dataclass(frozen=True)
class RecordOutcome:
    fail_count: int
    auto_disabled: bool


def _source(row: Any) -> Source:
    config = json.loads(row.config or "{}")
    entry, fails = config.get("entry", {}), row.fail_count or 0
    # Only record_result leaves a disabled row with this many failures: a source is switched off the moment it gets there.
    auto_disabled = not row.enabled and not row.retired and fails >= AUTO_DISABLE_AFTER
    return Source(
        id=row.id, seed_id=row.seed_id, seed_version=row.seed_version, scope=row.scope, region=row.region, name=row.name or "",
        sector=row.sector, tier=row.tier, is_agency=bool(row.is_agency), kind=row.kind, provider=row.provider,
        config={"entry": entry, "location_policy": config.get("location_policy", "standard")},
        evidence=row.evidence, scrape_status=row.scrape_status, verified_on=row.verified_on, enabled=bool(row.enabled),
        user_modified=bool(row.user_modified), retired=bool(row.retired), last_ok_at=from_iso(row.last_ok_at),
        fail_count=fails, job_family=row.job_family, auto_disabled=auto_disabled,
        careers_url=careers_url(row.provider, entry, row.evidence))


class SourcesStore:
    def __init__(self, engine: Engine, now=lambda: datetime.now(UTC)) -> None:
        self._engine = engine
        self._now = now

    # ------------------------------------------------------------------ reads
    def list(self) -> list[Source]:
        with read_connection(self._engine) as conn:
            rows = conn.execute(select(S).order_by(S.c.tier.is_(None), S.c.tier, S.c.name, S.c.id).limit(MAX_LIST)).all()
        found = []
        for row in rows:
            try:
                found.append(_source(row))
            except ValueError:
                continue  # a row with an unreadable config is left out of the list (and never scanned)
        return found

    def health(self) -> list[SourceHealth]:
        return [SourceHealth(source_id=s.id, name=s.name, enabled=s.enabled and not s.retired, status=s.scrape_status,
                             last_ok_at=s.last_ok_at, fail_count=s.fail_count, last_count=None, last_elapsed_ms=None)
                for s in self.list()]

    # ------------------------------------------------------------------ user edits
    def set_enabled(self, ids: list[int], enabled: bool) -> int:
        """Bulk enable/disable. The row becomes user_modified, so a later seed import keeps the choice; enabling a
        source forgives its failure streak. Retired rows are not touched."""
        values: dict[str, Any] = {"enabled": int(enabled), "user_modified": 1}
        if enabled:
            values["fail_count"] = 0
        with write_transaction(self._engine) as conn:
            return conn.execute(update(S).where(S.c.id.in_(ids), S.c.retired == 0).values(**values)).rowcount

    def add_custom(self, body: SourceCustom) -> Source:
        entry_config = {"entry": body.entry, "location_policy": body.location_policy}
        with write_transaction(self._engine) as conn:
            count = conn.execute(select(S.c.id).where(S.c.scope == "custom")).all()
            if len(count) >= MAX_CUSTOM_SOURCES:
                raise TooManySources(f"at most {MAX_CUSTOM_SOURCES} custom sources")
            result = conn.execute(insert(S).values(
                scope="custom", region=body.region, name=body.name, kind=body.kind, provider=body.provider,
                config=json.dumps(entry_config, sort_keys=True, separators=(",", ":")), enabled=1, user_modified=1, retired=0,
                fail_count=0, job_family=body.job_family))
            new_id = int(result.inserted_primary_key[0])
        return self.get(new_id)

    def get(self, source_id: int) -> Source:
        with read_connection(self._engine) as conn:
            row = conn.execute(select(S).where(S.c.id == source_id)).first()
        if row is None:
            raise SourceNotFound(str(source_id))
        return _source(row)

    # ------------------------------------------------------------------ scan results (worker)
    def scannable(self) -> list[ScanSource]:
        with read_connection(self._engine) as conn:
            rows = conn.execute(select(S).where(S.c.enabled == 1, S.c.retired == 0, S.c.provider.is_not(None))
                                .order_by(S.c.tier.is_(None), S.c.tier, S.c.id).limit(MAX_LIST)).all()
        found = []
        for row in rows:
            try:
                found.append(ScanSource(source_id=row.id, provider=row.provider, entry=json.loads(row.config or "{}").get("entry", {})))
            except ValueError:
                continue
        return found

    def record_result(self, source_id: int, status: str) -> RecordOutcome | None:
        """Apply one `source_result` line. None when the source no longer exists."""
        now = to_iso(self._now())
        with write_transaction(self._engine) as conn:
            row = conn.execute(select(S.c.fail_count, S.c.enabled).where(S.c.id == source_id)).first()
            if row is None:
                return None
            fails, values = row.fail_count or 0, {"scrape_status": status}
            disabled = False
            if status in HEALTHY:
                fails, values["last_ok_at"], values["fail_count"] = 0, now, 0
            elif status not in NOT_A_FAILURE:
                fails += 1
                values["fail_count"] = fails
                if fails >= AUTO_DISABLE_AFTER and row.enabled:
                    # user_modified: the seed import keeps a row's `enabled` once it is set, so a restart does not switch a
                    # broken source back on (and log it as disabled again). The user can re-enable it (PATCH /api/sources).
                    values["enabled"], values["user_modified"], disabled = 0, 1, True
            conn.execute(update(S).where(S.c.id == source_id).values(**values))
            if disabled:
                conn.execute(insert(tables.event_log).values(
                    ts=now, action="source.auto_disabled", object_type="source", object_id=str(source_id),
                    meta=json.dumps({"status": status, "fail_count": fails})))
        return RecordOutcome(fail_count=fails, auto_disabled=disabled)

    def start_cycle(self, run_id: int | None, total: int) -> int:
        with write_transaction(self._engine) as conn:
            result = conn.execute(insert(tables.scan_cycles).values(run_id=run_id, started_at=to_iso(self._now()), sources_total=total))
            return int(result.inserted_primary_key[0])

    def finish_cycle(self, cycle_id: int, ok: int, failed: list[dict[str, str]], postings_new: int) -> None:
        with write_transaction(self._engine) as conn:
            conn.execute(update(tables.scan_cycles).where(tables.scan_cycles.c.id == cycle_id).values(
                finished_at=to_iso(self._now()), sources_ok=ok, sources_failed=json.dumps(failed), postings_new=postings_new))
