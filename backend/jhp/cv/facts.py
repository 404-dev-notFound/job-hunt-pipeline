"""Fact base: cards built from a parsed CV, the substring quote check, edit/confirm rules, and the prompt block.

Only `confirmed` cards ever reach a prompt (`prompt_block`). A card is `cv_quote` only when its source quote is a
verbatim substring of the extracted CV text; anything else is `derived_unverified` and needs an explicit user edit
or confirmation. Cards whose content looks like an attempt to address the model are `user_cannot_confirm`.
"""
from __future__ import annotations

import json
import re
import unicodedata
from decimal import Decimal
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

from contracts import tables
from contracts.llm_outputs import FactKey, FactValue, ParsedCv, fact_data_to_dict
from contracts.models import FactCard, FactPatch
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import Engine, select, update

from jhp.cv.claims import numeric_claims

_DATA = TypeAdapter(dict[FactKey, FactValue])
_FOLD = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", " ": " "})
_UNSAFE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]|untrusted_posting|</?\s*system\b|ignore (?:all |the )?(?:previous|above) instructions", re.I)
MAX_DATA_KEYS = 20


class FactError(ValueError):
    """A fact edit that must be refused; `status` is the HTTP status the API maps it to."""

    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


def normalize_for_quote(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).translate(_FOLD).split())


def quote_is_substring(quote: str, text: str) -> bool:
    needle = normalize_for_quote(quote)
    return bool(needle) and needle in normalize_for_quote(text)


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v)
    elif isinstance(value, str):
        yield value


def looks_unsafe(data: dict[str, Any], quote: str | None) -> bool:
    return any(_UNSAFE.search(s) for s in [*_strings(data), quote or ""])


_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_YM = re.compile(r"^(\d{4})-(\d{2})$")
_YEAR = re.compile(r"^(?:19|20)\d{2}$")


def _scalars(value: Any) -> Iterable[Any]:
    if isinstance(value, dict):
        for v in value.values():
            yield from _scalars(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _scalars(v)
    elif value is not None and not isinstance(value, bool):
        yield value


def _token_in(text: str, haystack: str) -> bool:
    """`text` appears as WHOLE tokens: not inside another word (Java in JavaScript, Rust in Trust, SQL in NoSQL)."""
    left = r"(?<![a-z0-9+#&])" if text.startswith(".") else r"(?<![a-z0-9+#&.])"
    return re.search(rf"{left}{re.escape(text)}(?![a-z0-9+#&])", haystack) is not None


def _number_in(quote: str, number: float | int) -> bool:
    """The number is a whole numeric token of the quote (3 is not in 3.5 or 1,300; 'three' counts, 40 matches 40%)."""
    wanted = format(Decimal(str(number)).normalize(), "f")
    return wanted in {claim.rstrip("%") for claim in numeric_claims(quote)}


def value_in_quote(value: Any, quote: str) -> bool:
    """True when a data value is visible in the quote as whole tokens (dates may be written 'Mar 2021' for '2021-03')."""
    folded = normalize_for_quote(quote).casefold()
    if isinstance(value, (int, float)):
        return _number_in(folded, value)
    text = normalize_for_quote(str(value)).casefold()
    if not text:
        return True
    ym = _YM.match(text)
    if ym:
        month = _MONTHS[int(ym.group(2)) - 1] if 1 <= int(ym.group(2)) <= 12 else None
        return (month is not None and _token_in(ym.group(1), folded)
                and (re.search(rf"\b{month}[a-z]*\b", folded) is not None or _token_in(ym.group(2), folded)))
    return _token_in(text, folded)


def data_supported_by_quote(data: dict[str, Any], quote: str) -> bool:
    """Every scalar in `data` must be visible in the quote: the quote is the evidence, not just a label on the card."""
    return all(value_in_quote(v, quote) for v in _scalars(data))


def canonical(kind: str, data: dict[str, Any]) -> str:
    return kind + "|" + json.dumps(data, sort_keys=True, ensure_ascii=False).casefold()


def build_cards(parsed: ParsedCv, cv_text: str, document_id: int | None, start_ord: int = 0) -> list[FactCard]:
    """One unverified card per parsed fact. The quote check decides cv_quote vs derived_unverified."""
    seen: set[str] = set()
    cards: list[FactCard] = []
    for fact in parsed.facts:
        data = fact_data_to_dict(fact.data)
        key = canonical(fact.kind, data)
        if key in seen:
            continue
        seen.add(key)
        if looks_unsafe(data, fact.source_quote):
            provenance, quote = "user_cannot_confirm", None
        elif quote_is_substring(fact.source_quote, cv_text) and data_supported_by_quote(data, fact.source_quote):
            provenance, quote = "cv_quote", fact.source_quote
        else:
            provenance, quote = "derived_unverified", None
        cards.append(FactCard(kind=fact.kind, data=data, source_document_id=document_id, source_quote=quote,
                              status="unverified", provenance=provenance, ord=start_ord + len(cards)))
    return cards


def bullet_cards(bullets: Sequence[tuple[str, str]], cv_text: str, document_id: int | None, start_ord: int = 0) -> list[FactCard]:
    """Deterministic `bullet` facts from the user's own base .tex: (entry header, bullet text) pairs."""
    cards = []
    for header, text in bullets:
        if not quote_is_substring(text, cv_text) or looks_unsafe({"text": text}, text):
            continue
        data: dict[str, Any] = {"text": text[:1000]}
        if header:
            data["entry"] = header[:300]
        cards.append(FactCard(kind="bullet", data=data, source_document_id=document_id, source_quote=text[:2000],
                              status="unverified", provenance="cv_quote", ord=start_ord + len(cards)))
    return cards


def validate_data(data: dict[str, Any]) -> dict[str, Any]:
    if len(data) > MAX_DATA_KEYS:
        raise FactError("too many fields")
    try:
        return dict(_DATA.validate_python(data))
    except ValidationError as exc:
        raise FactError(f"invalid fact data: {exc.errors()[0]['msg']}") from exc


def apply_patch(card: FactCard, patch: FactPatch, now: datetime) -> FactCard:
    """The card after a user edit. Provenance and quotes are server-owned: an edit makes the card `user_typed`."""
    changes: dict[str, Any] = {}
    data = card.data
    if patch.data is not None and patch.data != card.data:
        data = validate_data(patch.data)
        if looks_unsafe(data, None):
            raise FactError("this text cannot be used as a fact")
        changes.update(data=data, provenance="user_typed", source_quote=None)
    if patch.status == "confirmed":
        if card.provenance == "user_cannot_confirm" and "provenance" not in changes:
            raise FactError("this fact cannot be confirmed; edit it first", status=409)
        changes.update(status="confirmed", confirmed_at=now)
    elif patch.status is not None:
        changes.update(status=patch.status, confirmed_at=None)
    elif "data" in changes:
        changes.update(status="unverified", confirmed_at=None)  # an edit un-confirms until the user confirms again
    return card.model_copy(update=changes)


def prompt_block(cards: Iterable[FactCard]) -> str:
    """Trusted prefix block for prompts. Confirmed cards only: anything else is dropped here, not by the caller."""
    lines = [f"[{c.id}] {c.kind}: {json.dumps(c.data, ensure_ascii=False, sort_keys=True)}"
             for c in cards if c.status == "confirmed" and c.id is not None]
    return "Confirmed facts (cite by id):\n" + "\n".join(lines)


class FactStore:
    """fact_base over SQLAlchemy Core (WP5 owns the table)."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @staticmethod
    def _card(row: Any) -> FactCard:
        return FactCard(
            id=row.id, kind=row.kind, data=json.loads(row.data), source_document_id=row.source_document_id,
            source_quote=row.source_quote, status=row.status, provenance=row.provenance,
            confirmed_at=datetime.fromisoformat(row.confirmed_at) if row.confirmed_at else None,
            supersedes=row.supersedes, ord=row.ord,
        )

    def list(self, status: str | None = None) -> list[FactCard]:
        query = select(tables.fact_base).order_by(tables.fact_base.c.ord, tables.fact_base.c.id)
        if status:
            query = query.where(tables.fact_base.c.status == status)
        with self._engine.connect() as conn:
            return [self._card(r) for r in conn.execute(query)]

    def confirmed(self) -> list[FactCard]:
        return self.list("confirmed")

    def get(self, fact_id: int) -> FactCard | None:
        with self._engine.connect() as conn:
            row = conn.execute(select(tables.fact_base).where(tables.fact_base.c.id == fact_id)).first()
        return self._card(row) if row else None

    def add_many(self, cards: Iterable[FactCard]) -> list[int]:
        ids: list[int] = []
        with self._engine.begin() as conn:
            existing = {canonical(c.kind, c.data) for c in self._all(conn)}
            for card in cards:
                if canonical(card.kind, card.data) in existing:
                    continue
                existing.add(canonical(card.kind, card.data))
                result = conn.execute(tables.fact_base.insert().values(
                    kind=card.kind, data=json.dumps(card.data, ensure_ascii=False), source_document_id=card.source_document_id,
                    source_quote=card.source_quote, status=card.status, provenance=card.provenance,
                    confirmed_at=card.confirmed_at.isoformat() if card.confirmed_at else None,
                    supersedes=card.supersedes, ord=card.ord))
                ids.append(int(result.inserted_primary_key[0]))
        return ids

    def _all(self, conn: Any) -> list[FactCard]:
        return [self._card(r) for r in conn.execute(select(tables.fact_base))]

    def save(self, card: FactCard) -> None:
        with self._engine.begin() as conn:
            conn.execute(update(tables.fact_base).where(tables.fact_base.c.id == card.id).values(
                data=json.dumps(card.data, ensure_ascii=False), source_quote=card.source_quote, status=card.status,
                provenance=card.provenance, confirmed_at=card.confirmed_at.isoformat() if card.confirmed_at else None))

    def confirm_all(self, now: datetime) -> int:
        """Confirm every unverified card whose quote was verified (cv_quote). Returns how many."""
        with self._engine.begin() as conn:
            result = conn.execute(update(tables.fact_base).where(
                tables.fact_base.c.status == "unverified", tables.fact_base.c.provenance == "cv_quote",
            ).values(status="confirmed", confirmed_at=now.isoformat()))
        return int(result.rowcount)
