"""The fact sheet a draft is written from: one line per confirmed fact, `[F7] bullet: <its words>`, in the order of the CV."""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

from contracts.models import FactCard

from jhp.llm.prompts import MAX_CONTEXT_CHARS

_RANGE_DASH = re.compile(r"(?<=\w)[\u2013\u2014](?=\w)")  # "60-65%" with an en dash: copied exactly it would fail the dash rule of the gate
LEFT_OUT = frozenset({"contact"})  # name, email and phone are no material for a draft
OWNERS = frozenset({"experience", "project"})
UNKNOWN_OWNER = "Note: the sheet does not say which employer or project a bullet belongs to. Do not name one next to a bullet."


def _words(value: object) -> str:
    if isinstance(value, Mapping):
        return "; ".join(f"{k}: {_words(v)}" for k, v in value.items() if v not in (None, "", []))
    if isinstance(value, (list, tuple)):
        return ", ".join(_words(v) for v in value)
    return " ".join(_RANGE_DASH.sub("-", str(value)).split())


def fact_line(card: FactCard) -> str:
    text = card.data.get("text")
    return _words(text) if isinstance(text, str) and len(card.data) == 1 else _words(card.data)


def _bullets_follow_owners(cards: list[FactCard]) -> bool:
    """False when experience lines stand together: then a bullet's place in the list says nothing about its employer."""
    kinds = [c.kind for c in cards if c.kind in OWNERS or c.kind == "bullet"]
    return "bullet" not in kinds or not any(a == b == "experience" for a, b in zip(kinds, kinds[1:], strict=False))


def fact_sheet(cards: Iterable[FactCard]) -> str:
    """Confirmed facts only, whole lines, never longer than a prompt block may be."""
    usable = [c for c in cards if c.status == "confirmed" and c.id is not None and c.kind not in LEFT_OUT]
    lines = [] if _bullets_follow_owners(usable) else [UNKNOWN_OWNER]
    size = sum(len(line) + 1 for line in lines)
    for card in usable:
        line = f"[F{card.id}] {card.kind}: {fact_line(card)}"
        size += len(line) + 1
        if size > MAX_CONTEXT_CHARS:
            break
        lines.append(line)
    return "\n".join(lines)
