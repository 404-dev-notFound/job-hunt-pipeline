"""Undo the switch-offs of older versions, which turned a source off after five failures of any kind.

Runs on every start before the seed import (`import_default_seed`) and by hand:

    docker compose exec worker python -m jhp.sources.recover [--dry-run]

An older version left this on a row it switched off: enabled 0, user_modified 1, fail_count at the limit, and a
`source.auto_disabled` line in `event_log` with the status. Nothing the user does looks like that: switching a source on sets
fail_count to 0, and the event is only ever written by the scan. One case is unclear, a bulk "off" by the user after the
event (it may have covered the row), and then the row is left alone.

For each such row:
  * a passing problem (network, timeout, ...): on again, with a clean slate;
  * a permanent one (board gone, robots.txt): stays off, but no longer counts as the user's choice, so a corrected seed
    entry can switch it on;
Afterwards the row no longer matches, so running this again changes nothing.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Connection, Engine, select, update

from contracts import tables
from jhp.db.engine import write_transaction
from jhp.pipeline.clock import from_iso
from jhp.sources.health import AUTO_DISABLE_AFTER, PERMANENT

S, EVENTS = tables.sources, tables.event_log
# Sources with an adapter that every seed before 2026-12-26 shipped switched off: one that was on, was on by the user's choice.
SHIPPED_OFF = frozenset({
    "airbus", "bp", "cloudera", "emirates-group", "hcltech", "lockheed-martin", "shell", "the-coca-cola-company-middle-east-al-ahlia",
    "totalenergies", "unilever", "wipro",
})


@dataclass
class Recovery:
    enabled: list[str] = field(default_factory=list)  # names of the sources that are on again
    released: list[str] = field(default_factory=list)  # still off, but under the seed's care again
    left_alone: list[str] = field(default_factory=list)  # the user may have switched them off too


def _meta(text: str | None) -> dict[str, Any]:
    try:
        value = json.loads(text or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _switch_offs(conn: Connection) -> dict[str, tuple[Any, str]]:
    """{source id: (time, status)} of the last switch-off by the app."""
    rows = conn.execute(select(EVENTS.c.ts, EVENTS.c.object_id, EVENTS.c.meta).where(EVENTS.c.action == "source.auto_disabled")).all()
    found: dict[str, tuple[Any, str]] = {}
    for ts, source_id, meta in rows:
        when, status = from_iso(ts), _meta(meta).get("status")
        if when and isinstance(status, str) and (source_id not in found or found[source_id][0] <= when):
            found[source_id] = (when, status)
    return found


def _last_bulk_off(conn: Connection) -> Any:
    rows = conn.execute(select(EVENTS.c.ts, EVENTS.c.meta).where(EVENTS.c.action == "sources.patch")).all()
    return max((when for ts, meta in rows if _meta(meta).get("enabled") is False and (when := from_iso(ts))), default=None)


def recover(engine: Engine, *, dry_run: bool = False) -> Recovery:
    report = Recovery()
    with write_transaction(engine) as conn:
        switch_offs, bulk_off = _switch_offs(conn), _last_bulk_off(conn)
        rows = conn.execute(select(S.c.id, S.c.name, S.c.scope, S.c.seed_id).where(
            S.c.enabled == 0, S.c.user_modified == 1, S.c.retired == 0, S.c.fail_count >= AUTO_DISABLE_AFTER)).all()
        for row in rows:
            event, name = switch_offs.get(str(row.id)), row.name or str(row.id)
            if event is None:
                continue
            when, status = event
            if bulk_off is not None and bulk_off >= when:
                report.left_alone.append(name)
                continue
            chosen_by_user = row.scope != "seed" or row.seed_id in SHIPPED_OFF
            values: dict[str, Any] = {} if chosen_by_user else {"user_modified": 0}
            if status not in PERMANENT:
                values |= {"enabled": 1, "fail_count": 0, "next_retry_at": None}
                report.enabled.append(name)
            elif values:
                values |= {"status_reason": "robots_disallowed" if status == "robots_disallowed" else "auto_disabled"}
                report.released.append(name)
            if values and not dry_run:
                conn.execute(update(S).where(S.c.id == row.id).values(**values))
    return report


def main(argv: list[str] | None = None, engine: Engine | None = None) -> int:
    from jhp.db.engine import create_db_engine, database_path

    args = sys.argv[1:] if argv is None else argv
    if set(args) - {"--dry-run"}:
        sys.stderr.write("usage: python -m jhp.sources.recover [--dry-run]\n")
        return 2
    report = recover(engine or create_db_engine(database_path()), dry_run="--dry-run" in args)
    for title, names in (("switched on again", report.enabled), ("still off, a corrected seed entry can switch them on", report.released),
                         ("left alone, you may have switched them off", report.left_alone)):
        sys.stdout.write(f"{title}: {len(names)}" + (f" ({', '.join(sorted(names))})" if names else "") + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
