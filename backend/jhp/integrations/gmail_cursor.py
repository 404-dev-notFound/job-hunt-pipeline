"""Where the Gmail sync stands: the `gmail_state` row (internal, never exported; message ids only, no mail content).

The history id says how far the mailbox was LISTED, not how far it was read: listed messages wait in `queue` until they
are read (at most MAX_MESSAGES_PER_POLL per poll, the next poll continues), and a message whose download failed for a temporary reason waits in `retry` with its attempt count. So a
Gmail outage delays mail but never loses it.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Any

_MESSAGE_ID = re.compile(r"[A-Za-z0-9]{1,64}")


@dataclass(frozen=True)
class RetryEntry:
    message_id: str
    attempts: int = 0


@dataclass(frozen=True)
class SyncCursor:
    history_id: str | None = None
    queue: tuple[str, ...] = ()
    retry: tuple[RetryEntry, ...] = ()
    list_token: str | None = None  # an unfinished full sync continues from this page of the message list

    @classmethod
    def from_config(cls, config: dict[str, Any]) -> SyncCursor:
        """Rows written before the queue existed hold only `history_id`; anything malformed is dropped."""
        queue = config.get("queue")
        retry = config.get("retry")
        entries = [RetryEntry(k, v) for k, v in retry.items() if isinstance(v, int) and v >= 0] if isinstance(retry, dict) else []
        history_id, list_token = config.get("history_id"), config.get("list_token")
        return cls(history_id=str(history_id) if history_id else None, list_token=list_token if isinstance(list_token, str) else None,
                   retry=tuple(e for e in entries if _MESSAGE_ID.fullmatch(e.message_id))).with_new(queue if isinstance(queue, list) else [])

    def to_config(self) -> dict[str, Any]:
        return {"history_id": self.history_id, "queue": list(self.queue), "retry": {e.message_id: e.attempts for e in self.retry},
                "list_token": self.list_token}

    def with_new(self, message_ids: Iterable[object]) -> SyncCursor:
        """Append listed messages once each, in order; ids already waiting (or not shaped like an id) are ignored."""
        known = {*self.queue, *(e.message_id for e in self.retry)}
        fresh = [m for m in dict.fromkeys(m for m in message_ids if isinstance(m, str)) if m not in known and _MESSAGE_ID.fullmatch(m)]
        return replace(self, queue=(*self.queue, *fresh))

    def next_batch(self, limit: int) -> list[RetryEntry]:
        """New messages first, so a failing one can never hold up the mail behind it."""
        return [*(RetryEntry(m) for m in self.queue), *self.retry][:limit]

    def after_batch(self, processed: Iterable[RetryEntry], keep: Iterable[RetryEntry]) -> SyncCursor:
        done = {e.message_id for e in processed}
        return replace(self, queue=tuple(m for m in self.queue if m not in done),
                       retry=(*(e for e in self.retry if e.message_id not in done), *keep))
