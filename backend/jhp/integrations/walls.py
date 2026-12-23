"""Wall events (login, CAPTCHA, "verify you are human", blocks) and the 3-in-24h circuit breaker.

A wall is never solved or worked around: clients stop at the first wall of a run and report it; the server
records it in `source_events` and pauses that source (for contrib tools) once it has seen
WALLS_BEFORE_PAUSE walls in WINDOW_HOURS, until the user re-enables the tier (`reset`).
"""
from __future__ import annotations

from datetime import timedelta
from urllib.parse import urlsplit

from sqlalchemy import Engine, delete, func, insert, select

from contracts import tables
from contracts.models import IngestEvent
from contracts.ports import Clock
from jhp.db.engine import write_transaction
from jhp.integrations.store import IntegrationsStore, SystemClock, iso, parse_iso

WALLS_BEFORE_PAUSE = 3
WINDOW_HOURS = 24
MAX_STORED_EVENTS = 500
STATE_ROW = "wall_state"
SOURCES = ("linkedin", "indeed", "wellfound", "hiringcafe")


def _origin_and_path(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}{parts.path}"[:300]


class WallLog:
    def __init__(self, engine: Engine, clock: Clock | None = None) -> None:
        self._engine = engine
        self._clock = clock or SystemClock()
        self._state = IntegrationsStore(engine, self._clock)

    def record(self, event: IngestEvent, client: str = "contrib") -> None:
        """Store one wall (url without query or fragment; the evidence is already a bounded plain string).

        Only contrib walls (type "wall") count toward the pause: a wall seen by the click-to-save extension is the
        user's own browsing and is kept for the record as type "wall_extension"."""
        with write_transaction(self._engine) as conn:
            conn.execute(insert(tables.source_events).values(
                source=event.source, type="wall" if client == "contrib" else "wall_extension", wall=event.wall, url=_origin_and_path(event.url),
                evidence=event.evidence, at=iso(self._clock.now())))
            total = conn.execute(select(func.count()).select_from(tables.source_events)).scalar_one()
            if total > MAX_STORED_EVENTS:
                oldest = conn.execute(select(tables.source_events.c.id).order_by(tables.source_events.c.id)
                                      .limit(total - MAX_STORED_EVENTS)).scalars().all()
                conn.execute(delete(tables.source_events).where(tables.source_events.c.id.in_(oldest)))

    def _window_start(self, source: str):
        start = self._clock.now() - timedelta(hours=WINDOW_HOURS)
        row = self._state.get(STATE_ROW)
        reset = parse_iso((row.config.get("reset_at", {}) if row else {}).get(source))
        return max(start, reset) if reset else start

    def recent_count(self, source: str) -> int:
        since = iso(self._window_start(source))
        with self._engine.connect() as conn:
            return conn.execute(
                select(func.count()).select_from(tables.source_events)
                .where(tables.source_events.c.source == source, tables.source_events.c.type == "wall",
                       tables.source_events.c.at > since)).scalar_one()

    def is_paused(self, source: str) -> bool:
        return self.recent_count(source) >= WALLS_BEFORE_PAUSE

    def reset(self, source: str) -> None:
        row = self._state.get(STATE_ROW)
        config = row.config if row else {}
        config.setdefault("reset_at", {})[source] = iso(self._clock.now())
        self._state.put(STATE_ROW, config, status="internal")
