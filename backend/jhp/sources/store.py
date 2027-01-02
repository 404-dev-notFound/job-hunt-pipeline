"""The `sources` table (WP2 owns it): reads for the API, user edits, and the health rules of the scan step.

Import-pure on purpose (SQLAlchemy and contracts only): the api serves the routes, the worker records scan results.
Health rules (`jhp.sources.health`, pinned by backend/tests/sources/test_store.py):
  * a healthy result (reachable, empty, partial, unverified_zero) stamps last_ok_at and resets fail_count;
  * `rate_limited` is the site telling us to slow down, not a broken source: scrape_status is recorded, fail_count
    is neither raised nor reset;
  * any other result raises fail_count. At AUTO_DISABLE_AFTER in a row a permanent-looking one switches the source off and
    writes an `event_log` row (`source.auto_disabled`); a passing one only sets next_retry_at, further away each time;
  * a failure during an outage of our own (`counted=False`) changes nothing;
  * switched off by the app = enabled 0 with fail_count >= AUTO_DISABLE_AFTER. `user_modified` stays what it was: it means
    "the user chose this", and a choice of the user, on or off, always starts from fail_count 0.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, and_, case, insert, or_, select, update

from contracts import tables
from contracts.api_models import Source, SourceCustom, SourceHealth
from contracts.models import ScanSource
from jhp.db.engine import read_connection, write_transaction
from jhp.pipeline.clock import from_iso, to_iso
from jhp.sources.job_boards import effective_entry, manual_url
from jhp.sources.health import AUTO_DISABLE_AFTER, HEALTHY, PERMANENT, is_failure, reason_for, retry_delay
from jhp.sources.links import careers_url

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
    manual = manual_url(row.seed_id, row.provider, entry)
    entry = effective_entry(row.provider, entry)
    denied = row.scrape_status == "robots_disallowed" and fails > 0
    # The marker of the health rules above: a choice of the user always starts from fail_count 0.
    auto_disabled = not row.enabled and not row.retired and fails >= AUTO_DISABLE_AFTER
    return Source(
        id=row.id, seed_id=row.seed_id, seed_version=row.seed_version, scope=row.scope, region=row.region, name=row.name or "",
        sector=row.sector, tier=row.tier, is_agency=bool(row.is_agency), kind=row.kind, provider=None if manual else row.provider,
        config={"entry": entry, "location_policy": config.get("location_policy", "standard")},
        evidence=row.evidence, scrape_status=row.scrape_status, verified_on=row.verified_on, enabled=bool(row.enabled) and not (manual or denied),
        user_modified=bool(row.user_modified), retired=bool(row.retired), last_ok_at=from_iso(row.last_ok_at),
        fail_count=fails, job_family=row.job_family, status_reason="no_adapter" if manual else row.status_reason, next_retry_at=from_iso(row.next_retry_at),
        auto_disabled=auto_disabled, careers_url=manual or careers_url(row.provider, entry, row.evidence))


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
                             last_ok_at=s.last_ok_at, fail_count=s.fail_count, last_count=None, last_elapsed_ms=None,
                             reason=s.status_reason, next_retry_at=s.next_retry_at)
                for s in self.list()]

    # ------------------------------------------------------------------ user edits
    def set_enabled(self, ids: list[int], enabled: bool) -> int:
        """Bulk enable/disable. A row this changes becomes user_modified, so a later seed import keeps the choice; one that
        already was that way stays under the seed's care ("select all" must not cut every source off from seed fixes),
        unless it was never scanned: then the wizard's first choice may still be waiting, and this newer one must win.
        The failure streak and the wait for the next retry are forgiven either way. Retired rows are not touched."""
        never_scanned = and_(S.c.last_ok_at.is_(None), S.c.fail_count == 0)
        is_choice = case((or_(S.c.enabled != int(enabled), never_scanned), 1), else_=S.c.user_modified)
        values: dict[str, Any] = {"enabled": int(enabled), "fail_count": 0, "next_retry_at": None, "user_modified": is_choice}
        with write_transaction(self._engine) as conn:
            if enabled:
                ids = [r.id for r in conn.execute(select(S).where(S.c.id.in_(ids)))
                       if not manual_url(r.seed_id, r.provider, json.loads(r.config or "{}").get("entry", {}))]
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
        """The sources to ask now: switched on, with an adapter, and not waiting for their next retry."""
        now = to_iso(self._now())
        with read_connection(self._engine) as conn:
            rows = conn.execute(select(S).where(S.c.enabled == 1, S.c.retired == 0, S.c.provider.is_not(None),
                                                or_(S.c.next_retry_at.is_(None), S.c.next_retry_at <= now))
                                .order_by(S.c.tier.is_(None), S.c.tier, S.c.id).limit(MAX_LIST)).all()
        found = []
        for row in rows:
            try:
                entry = json.loads(row.config or "{}").get("entry", {})
                if manual_url(row.seed_id, row.provider, entry) or (row.scrape_status == "robots_disallowed" and row.fail_count):
                    continue
                found.append(ScanSource(source_id=row.id, provider=row.provider, entry=effective_entry(row.provider, entry)))
            except ValueError:
                continue
        return found

    def record_result(self, source_id: int, status: str, count: int | None = None, *, counted: bool = True,
                      rate_limited: bool = False, robots_unreadable: bool = False) -> RecordOutcome | None:
        """Apply one `source_result` line. None when the source no longer exists. `counted=False`: the failure happened
        during an outage on our side, so the row keeps its last known state."""
        now = self._now()
        with write_transaction(self._engine) as conn:
            row = conn.execute(select(S.c.fail_count, S.c.enabled, S.c.config, S.c.provider).where(S.c.id == source_id)).first()
            if row is None:
                return None
            fails = row.fail_count or 0
            try:
                interval = effective_entry(row.provider, json.loads(row.config or "{}").get("entry", {})).get("min_poll_minutes")
                if rate_limited or status == "rate_limited":
                    interval = max(interval if type(interval) is int else 0, 60)
                if robots_unreadable:
                    interval = max(interval if type(interval) is int else 0, 360)
            except (ValueError, AttributeError):
                interval = None
            next_poll = to_iso(now + timedelta(minutes=interval)) if type(interval) is int and 1 <= interval <= 1440 else None
            if not is_failure(status):
                values: dict[str, Any] = {"scrape_status": status, "status_reason": reason_for(status, count)}
                if rate_limited:
                    values["status_reason"] = "rate_limited"
                if next_poll:
                    values["next_retry_at"] = next_poll
                if status in HEALTHY:
                    fails = 0
                    values |= {"last_ok_at": to_iso(now), "fail_count": 0, "next_retry_at": next_poll}
                conn.execute(update(S).where(S.c.id == source_id).values(**values))
                return RecordOutcome(fail_count=fails, auto_disabled=False)
            if not counted:
                return RecordOutcome(fail_count=fails, auto_disabled=False)
            fails += 1
            values, disabled = self._failure(status, fails, bool(row.enabled), now)
            if not disabled and next_poll:
                values["next_retry_at"] = max(next_poll, values.get("next_retry_at") or next_poll)
            conn.execute(update(S).where(S.c.id == source_id).values(**values))
            if disabled:
                conn.execute(insert(tables.event_log).values(
                    ts=to_iso(now), action="source.auto_disabled", object_type="source", object_id=str(source_id),
                    meta=json.dumps({"status": status, "fail_count": fails})))
        return RecordOutcome(fail_count=fails, auto_disabled=disabled)

    @staticmethod
    def _failure(status: str, fails: int, enabled: bool, now: datetime) -> tuple[dict[str, Any], bool]:
        """(column values, switched off now?) for the `fails`-th failure in a row."""
        values: dict[str, Any] = {"scrape_status": status, "fail_count": fails, "next_retry_at": None,
                                  "status_reason": "robots_disallowed" if status == "robots_disallowed" else None}
        if status in PERMANENT:
            if fails < AUTO_DISABLE_AFTER or not enabled:
                return values, False
            return values | {"enabled": 0, "status_reason": values["status_reason"] or "auto_disabled"}, True
        delay = retry_delay(fails)
        if delay is not None:
            values |= {"next_retry_at": to_iso(now + delay), "status_reason": "retry_scheduled"}
        return values, False

    def start_cycle(self, run_id: int | None, total: int) -> int:
        with write_transaction(self._engine) as conn:
            result = conn.execute(insert(tables.scan_cycles).values(run_id=run_id, started_at=to_iso(self._now()), sources_total=total))
            return int(result.inserted_primary_key[0])

    def finish_cycle(self, cycle_id: int, ok: int, failed: list[dict[str, str]], postings_new: int) -> None:
        with write_transaction(self._engine) as conn:
            conn.execute(update(tables.scan_cycles).where(tables.scan_cycles.c.id == cycle_id).values(
                finished_at=to_iso(self._now()), sources_ok=ok, sources_failed=json.dumps(failed), postings_new=postings_new))
