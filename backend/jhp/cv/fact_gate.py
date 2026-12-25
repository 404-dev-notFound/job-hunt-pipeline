"""Fact gate: every claim in model wording must trace to a confirmed fact (or the slot's own base text).

Derived from the verify-cv-facts gate of the upstream job-search agent project (c) Santiago Fernández de Valderrama, MIT licence. Behaviours ported from its
verify-cv-facts.mjs: no new numbers, no invented employer/title/date/skill, scope-verb inflation, verb drift,
reach claims, delegated authorship, forbidden/warn phrases, verdicts block|warn|pass. The payload contract
(fact ids and wording only, no field for header or dates) is from its cv-payload-schema.

Slot-level failures fall back to the slot's base text; unknown ids or structural damage reject the whole payload.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from contracts.models import EntryEdit, FactCard, GuardCheck, SkillsEdit, SlotText, TailoredCV

from jhp.cv import claims as cl
from jhp.cv.latex_text import escape_latex
from jhp.cv.slots import MAX_SLOT_TEXT, Slot, SlotMap

FALLBACK_LIMIT = 0.20
DASHES = ("–", "—", "--")
DEFAULT_FORBIDDEN = ("rockstar", "ninja", "guru", "wizard", "world-class", "best-in-class", "synergy", "think outside the box")
DEFAULT_WARN = ("passionate about", "results-driven", "team player", "go-getter", "detail-oriented", "dynamic")


@dataclass(frozen=True)
class GateConfig:
    forbidden_phrases: tuple[str, ...] = DEFAULT_FORBIDDEN
    warn_phrases: tuple[str, ...] = DEFAULT_WARN
    allow_metrics: tuple[str, ...] = ()
    allow_facts: tuple[str, ...] = ()


def fact_text(card: FactCard) -> str:
    """Everything a confirmed fact vouches for: its data values and its source quote."""
    parts: list[str] = []

    def walk(value: object) -> None:
        if isinstance(value, Mapping):
            for v in value.values():
                walk(v)
        elif isinstance(value, (list, tuple)):
            for v in value:
                walk(v)
        elif value is not None:
            parts.append(str(value))

    walk(card.data)
    if card.source_quote:
        parts.append(card.source_quote)
    return "\n".join(parts)


@dataclass(frozen=True)
class Grounding:
    """What a piece of wording may rely on.

    allowed_text: the only source of claims about the candidate (cited facts, base CV, profile).
    entity_phrases: verbatim names that may be MENTIONED (the target company, role, contact): they are masked out
        before tool/entity checks, never added to the vocabulary, and never when written as a past title ("as ...").
    posting_text: its numbers, names and tools count only inside a requirement citation, and only where the caller sets
        `allow_posting_numbers` (drafts). CV slots pass neither entity phrases nor posting text.
    """

    allowed_text: str
    entity_phrases: tuple[str, ...] = ()
    posting_text: str = ""
    allow_posting_numbers: bool = False

    @property
    def vocab(self) -> set[str]:
        return cl.vocabulary(self.allowed_text)


def _mask_entities(text: str, phrases: Sequence[str]) -> str:
    for phrase in sorted({p.strip() for p in phrases if p and len(p.strip()) > 1}, key=len, reverse=True):
        text = re.sub(rf"(?<!\bas )(?<!\bas a )(?<!\bas an )(?<!\bas the ){re.escape(phrase)}", " ", text, flags=re.IGNORECASE)
    return text


def _mask_requirement_terms(text: str, posting_text: str) -> str:
    """Drops names and tools of the posting where the text only repeats the posting's requirement ("the role asks for Rust").
    The same word anywhere else ("I know Rust") is still a claim about the candidate."""
    known, folded = cl.vocabulary(posting_text), cl.fold(posting_text)
    for start, end in reversed(cl.requirement_mentions(text)):  # from the end: earlier spans stay valid
        part = text[start:end]
        terms = {t for t in cl.tool_claims(part) if t in known}
        terms |= {e for e in cl.entity_claims(f"x {part}") if re.search(rf"(?<!\w){re.escape(e)}(?!\w)", folded)}
        for term in sorted(terms, key=len, reverse=True):
            part = re.sub(rf"(?<!\w){re.escape(term)}(?!\w)", " ", part, flags=re.IGNORECASE)
        text = text[:start] + part + text[end:]
    return text


def check_text(text: str, grounding: Grounding, cfg: GateConfig = GateConfig(), *, slot_id: str | None = None,
               base_text: str | None = None) -> list[GuardCheck]:
    """Every finding for one piece of model wording (block and warn). Empty list = clean."""

    def hit(code: str, severity: str, message: str) -> GuardCheck:
        return GuardCheck(code=code, severity=severity, message=message[:300], slot_id=slot_id)

    out: list[GuardCheck] = []
    if not text.strip():
        return [hit("empty_text", "block", "wording is empty")]
    if re.search(r"[\\{}]|[\x00-\x08\x0b-\x1f\x7f]", text):
        out.append(hit("latex_in_text", "block", "wording contains backslashes, braces or control characters"))
    if any(d in text for d in DASHES):
        out.append(hit("dash_character", "block", "en/em dashes and -- are not allowed; use a plain hyphen"))
    try:
        escape_latex(text)
    except ValueError:
        out.append(hit("unrenderable", "block", "wording contains a character that cannot be set in the CV"))
    allowed_nums = cl.numeric_claims(grounding.allowed_text) | {c for m in cfg.allow_metrics for c in cl.numeric_claims(m)}
    if grounding.allow_posting_numbers:
        allowed_nums |= cl.requirement_cited_numbers(text) & cl.numeric_claims(grounding.posting_text)
    for claim in sorted(cl.numeric_claims(text) - allowed_nums):
        code = "invented_date" if cl.is_year(claim) else "invented_metric"
        out.append(hit(code, "block", f"number {claim} is not in the cited facts"))
    allowed_pairs = cl.number_noun_pairs(grounding.allowed_text)
    if grounding.allow_posting_numbers:
        allowed_pairs |= cl.number_noun_pairs(cl.requirement_cited_text(text)) & cl.number_noun_pairs(grounding.posting_text)
    for number, noun in sorted(cl.number_noun_pairs(text) - allowed_pairs):
        if number in allowed_nums:  # the number exists, but it counts something else in the cited facts
            out.append(hit("invented_metric", "block", f"'{number} {noun}' is not what the cited facts count"))
    for word in sorted(cl.quantity_words(text) - cl.quantity_words(grounding.allowed_text)):
        out.append(hit("invented_metric", "block", f"size claim '{word}' is not in the cited facts"))
    vocab = grounding.vocab
    waived = {w.casefold() for w in cfg.allow_facts}
    scan = _mask_entities(text, grounding.entity_phrases)
    if grounding.allow_posting_numbers:
        scan = _mask_requirement_terms(scan, grounding.posting_text)
    for tool in sorted(cl.tool_claims(scan)):
        if tool not in vocab and tool not in waived:
            out.append(hit("invented_skill", "block", f"'{tool}' is not in the cited facts"))
    for entity in sorted(cl.entity_claims(scan)):
        words = [w.rstrip(".") for w in entity.split()]
        if entity not in waived and not all(cl.known_word(w, vocab) for w in words):
            code = "invented_title" if _after_as(text, entity) else "invented_employer"
            out.append(hit(code, "block", f"'{entity}' is not in the cited facts"))
    sources = [t for t in (grounding.allowed_text, base_text) if t]
    for clause in cl.scope_inflations(text, sources):
        out.append(hit("scope_inflation", "block", f"claims more ownership than the source: {clause}"))
    for clause in cl.delegated_authorship(text, sources):
        out.append(hit("delegated_authorship", "block", f"source says this work was delegated: {clause}"))
    for verb in cl.verb_drift(text, sources):
        out.append(hit("verb_drift", "warn", f"opening verb '{verb}' does not appear in the sources"))
    for phrase in cl.unsupported_reach(text, "\n".join(sources)):
        out.append(hit("unsupported_reach", "warn", f"reach claim '{phrase}' is not stated in the sources"))
    low = text.casefold()
    out.extend(hit("forbidden_phrase", "block", f"forbidden phrase '{p}'") for p in cfg.forbidden_phrases if p and p.casefold() in low)
    out.extend(hit("warn_phrase", "warn", f"cliche phrase '{p}'") for p in cfg.warn_phrases if p and p.casefold() in low)
    return out


def _wrong_entry(card: FactCard, header: str) -> bool:
    """A bullet/experience fact that names its entry or employer must match the entry it is cited under."""
    head = set(re.findall(r"[a-z0-9]+", cl.fold(header)))
    for key in ("entry", "employer", "company"):
        value = card.data.get(key)
        if isinstance(value, str) and value.strip():
            owner = set(re.findall(r"[a-z0-9]+", cl.fold(value)))
            if owner and not owner <= head and not head <= owner:
                return True
    return False


def _after_as(text: str, entity: str) -> bool:
    return re.search(rf"\bas\s+(?:an?\s+|the\s+)?{re.escape(entity)}", text, re.I) is not None


def blocked(checks: Iterable[GuardCheck]) -> bool:
    return any(c.severity == "block" for c in checks)


# --------------------------------------------------------------------------- payload gate

@dataclass(frozen=True)
class GateOutcome:
    payload: TailoredCV
    checks: list[GuardCheck]
    fallbacks: int
    edits: int
    structural_failure: bool
    rearranged: bool = False  # bullets moved or dropped: a real change, but no wording to ground

    @property
    def fallback_ratio(self) -> float:
        return self.fallbacks / self.edits if self.edits else 0.0

    @property
    def use_base(self) -> bool:
        return self.structural_failure or self.unchanged or self.fallback_ratio > FALLBACK_LIMIT

    @property
    def unchanged(self) -> bool:
        return self.edits == 0 and not self.rearranged


@dataclass
class _Run:
    smap: SlotMap
    facts: Mapping[int, FactCard]
    company: str
    role: str
    posting_text: str
    cfg: GateConfig
    checks: list[GuardCheck] = field(default_factory=list)
    fallbacks: int = 0
    edits: int = 0
    structural: bool = False
    rearranged: bool = False

    def structure(self, code: str, message: str, slot_id: str | None = None) -> None:
        self.structural = True
        self.checks.append(GuardCheck(code=code, severity="block", message=message[:300], slot_id=slot_id))

    def cited(self, fact_ids: Sequence[int], slot_id: str | None) -> list[FactCard] | None:
        cards = []
        for fid in fact_ids:
            card = self.facts.get(fid)
            if card is None:
                self.checks.append(GuardCheck(code="unknown_fact", severity="block", message=f"fact {fid} does not exist", slot_id=slot_id))
                return None
            if card.status != "confirmed":
                self.checks.append(GuardCheck(code="unconfirmed_fact", severity="block", message=f"fact {fid} is not confirmed", slot_id=slot_id))
                return None
            cards.append(card)
        return cards

    def verdict(self, text: str, fact_ids: Sequence[int], slot_id: str | None, base: Slot | None, extra: str = "",
                entry_header: str | None = None) -> bool:
        """True when the wording passes; findings are recorded either way."""
        self.edits += 1
        cards = self.cited(fact_ids, slot_id)
        if cards is None:
            self.fallbacks += 1
            return False
        misplaced = [c for c in cards if entry_header and _wrong_entry(c, entry_header)]
        if misplaced:
            self.fallbacks += 1
            self.checks.append(GuardCheck(code="fact_wrong_entry", severity="block", slot_id=slot_id,
                                          message=f"fact {misplaced[0].id} belongs to a different employer or entry"))
            self.checks.append(GuardCheck(code="bullet_fallback", severity="warn", message="kept the base text for this slot", slot_id=slot_id))
            return False
        allowed = "\n".join([fact_text(c) for c in cards] + ([base.text] if base else []) + ([extra] if extra else []))
        grounding = Grounding(allowed)  # nothing from the posting counts as grounding for a CV slot
        found = check_text(text, grounding, self.cfg, slot_id=slot_id, base_text=base.text if base else None)
        self.checks.extend(found)
        if blocked(found):
            self.fallbacks += 1
            self.checks.append(GuardCheck(code="bullet_fallback", severity="warn", message="kept the base text for this slot", slot_id=slot_id))
            return False
        return True


def gate_payload(payload: TailoredCV, smap: SlotMap, facts: Sequence[FactCard], *, company: str = "", role: str = "",
                 posting_text: str = "", cfg: GateConfig = GateConfig()) -> GateOutcome:
    run = _Run(smap, {f.id: f for f in facts if f.id is not None}, company, role, posting_text, cfg)
    summary = _gate_summary(run, payload)
    entries = [e for e in (_gate_entry(run, entry) for entry in payload.entries) if e is not None]
    skills = [s for s in (_gate_skills(run, skill) for skill in payload.skills) if s is not None]
    return GateOutcome(TailoredCV(summary=summary, entries=entries, skills=skills), run.checks, run.fallbacks, run.edits, run.structural,
                       run.rearranged)


def _gate_summary(run: _Run, payload: TailoredCV) -> SlotText | None:
    s = payload.summary
    if s is None:
        return None
    base = run.smap.summary
    if base is None and s.slot_id is None:  # offered, not asked for: the CV has nowhere to put it, the rest still counts
        run.checks.append(GuardCheck(code="summary_ignored", severity="info", message="this CV has no summary, so the proposed one was left out"))
        return None
    if base is None or (s.slot_id not in (None, base.id)):
        run.structure("unknown_slot", f"summary slot {s.slot_id!r} does not exist", s.slot_id)
        return None
    if s.text == base.text:
        return SlotText(slot_id=base.id, text=s.text, fact_ids=s.fact_ids)
    ok = run.verdict(s.text, s.fact_ids, base.id, base)
    return SlotText(slot_id=base.id, text=s.text, fact_ids=s.fact_ids) if ok else None


def _gate_entry(run: _Run, edit: EntryEdit) -> EntryEdit | None:
    entry = run.smap.entry(edit.entry_id)
    if entry is None:
        run.structure("unknown_slot", f"entry {edit.entry_id!r} does not exist", edit.entry_id)
        return None
    if not edit.bullets and not edit.dropped_slot_ids:
        return None  # listed without a change
    ids = {b.id: b for b in entry.bullets}
    seen: set[str] = set()
    for sid in [b.slot_id for b in edit.bullets if b.slot_id] + list(edit.dropped_slot_ids):
        if sid not in ids or sid in seen:
            run.structure("unknown_slot", f"slot {sid!r} is not a unique bullet of {entry.id}", sid)
            return None
        seen.add(sid)
    if set(edit.dropped_slot_ids) and len(set(edit.dropped_slot_ids)) >= len(ids):
        run.structure("structural", f"cannot drop every bullet of {entry.id}", entry.id)
        return None
    if not entry.bullets:  # a heading only (a certification): there is no list a bullet could go into
        run.edits, run.fallbacks = run.edits + 1, run.fallbacks + 1
        run.checks.append(GuardCheck(code="bullet_fallback", severity="warn", message="this entry has no bullets to edit", slot_id=entry.id))
        return None
    kept: list[SlotText] = []
    for b in edit.bullets:
        base = ids.get(b.slot_id) if b.slot_id else None
        if base is not None and b.text == base.text:
            kept.append(SlotText(slot_id=base.id, text=b.text, fact_ids=b.fact_ids))
        elif run.verdict(b.text, b.fact_ids, b.slot_id, base, extra="" if base else entry.header, entry_header=entry.header):
            kept.append(SlotText(slot_id=b.slot_id, text=b.text, fact_ids=b.fact_ids))
        elif base is not None and len(base.text) <= MAX_SLOT_TEXT:
            kept.append(SlotText(slot_id=base.id, text=base.text, fact_ids=b.fact_ids))  # base text stays in place
    listed = [b.slot_id for b in kept if b.slot_id]
    dropped = set(edit.dropped_slot_ids)
    order = listed + [b.id for b in entry.bullets if b.id not in listed and b.id not in dropped]  # as apply_edits renders it
    reordered = order != [b.id for b in entry.bullets if b.id not in dropped]
    needs_structure = bool(edit.dropped_slot_ids) or any(b.slot_id is None for b in kept) or reordered
    if needs_structure and not entry.contiguous:
        run.checks.append(GuardCheck(code="bullet_fallback", severity="warn", message="entry layout allows in-place edits only", slot_id=entry.id))
        run.fallbacks += 1
        run.edits += 1
        return None
    run.rearranged = run.rearranged or bool(dropped) or reordered
    return EntryEdit(entry_id=entry.id, bullets=kept, dropped_slot_ids=list(edit.dropped_slot_ids))


def _gate_skills(run: _Run, edit: SkillsEdit) -> SkillsEdit | None:
    slot = next((s for s in run.smap.skills if s.id == edit.slot_id), None)
    if slot is None:
        run.structure("unknown_slot", f"skills slot {edit.slot_id!r} does not exist", edit.slot_id)
        return None
    if tuple(edit.items) == slot.items:
        return edit
    run.edits += 1
    allowed = "\n".join([s.text for s in run.smap.skills] + [fact_text(f) for f in run.facts.values() if f.status == "confirmed"])
    bad = [i for i in edit.items if not _skill_supported(i, allowed)]
    dup = len({i.casefold() for i in edit.items}) != len(edit.items)
    for item in bad:
        run.checks.append(GuardCheck(code="invented_skill", severity="block", message=f"skill '{item[:40]}' is not in the confirmed facts", slot_id=slot.id))
    if bad or dup or not edit.items or any(d in i for i in edit.items for d in DASHES) or any(re.search(r"[\\{}]", i) for i in edit.items):
        run.fallbacks += 1
        run.checks.append(GuardCheck(code="bullet_fallback", severity="warn", message="kept the base skills line", slot_id=slot.id))
        return None
    return edit


_NEGATORS = frozenset({"not", "no", "never", "without", "lack", "lacks", "lacking", "non", "unfamiliar", "cannot", "can't", "don't", "limited"})


def _skill_supported(item: str, allowed: str) -> bool:
    """The item appears as whole tokens in the facts, and not right after a negation ('not proficient in Rust')."""
    folded, haystack = cl.fold(item), cl.fold(allowed)
    if not folded:
        return False
    for match in re.finditer(rf"(?<![a-z0-9+#]){re.escape(folded)}(?![a-z0-9+#])", haystack):
        before = re.findall(r"[a-z']+", haystack[max(0, match.start() - 40):match.start()])[-4:]
        if not _NEGATORS & set(before):
            return True
    return False
