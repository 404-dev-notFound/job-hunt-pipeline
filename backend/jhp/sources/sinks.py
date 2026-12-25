"""Adapters from the scan step's small ports to the tables other packages own (inbox: WP9's writer, network_log: WP1)."""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Engine

from contracts.models import NormalizedPosting
from contracts.ports import Clock
from jhp.db.logs import NetworkLog
from jhp.integrations.postings import client_id_for
from jhp.integrations.store import InboxWriter


class InboxSink:
    """Idempotent per URL: a posting the scanner reports again is not queued twice (client_id = origin + URL hash)."""

    def __init__(self, engine: Engine, clock: Clock | None = None) -> None:
        self._writer = InboxWriter(engine, clock)

    def add(self, posting: NormalizedPosting) -> bool:
        return self._writer.add(posting, client_id_for(posting.origin, posting.url))


class NetworkLogSink:
    def __init__(self, engine: Engine) -> None:
        self._log = NetworkLog(engine)

    def record(self, component: str, host: str, purpose: str, status: str, size: int) -> None:
        self._log.append(datetime.now(UTC), component, host, purpose, status, size)
