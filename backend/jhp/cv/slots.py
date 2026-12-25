"""Slots on the user's own .tex: immutable regions + editable slots with stable ids, and the deterministic renderer.

Editable: the summary paragraph, bullets (\\resumeItem / \\cvlistitem / \\cvitem / raw \\item) per entry, and skills
lines. Immutable by construction: the preamble, contact header, section titles and order, and every entry header
(role, dates, employer, school, award). The renderer substitutes escaped plain text at slot positions and leaves
every other byte untouched, so the identity payload renders byte-equal to the base file.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from contracts.models import EntryEdit, SkillsEdit, SlotText, TailoredCV

from jhp.cv.latex_text import UnrenderableText, brace_group, escape_latex, latex_to_text, mask_comments

DEFAULT_ITEM_MACROS = frozenset({"resumeItem", "resumeSubItem", "cvlistitem"})
DEFAULT_HEADER_MACROS = {"resumeSubheading": 4, "resumeSubSubheading": 2, "resumeProjectHeading": 2, "cventry": 6}
SECTION_MACROS = frozenset({"section", "section*", "cvsection"})
SECTION_KINDS = (
    ("summary", r"summary|profile|about|objective|statement|overview"),
    ("exp", r"experience|employment|work history|career"),
    ("edu", r"education|academic|qualification"),
    ("proj", r"project"),
    ("skills", r"skill|competenc|technolog|tools|stack"),
    ("cert", r"certif|licen|course|training"),
    ("award", r"award|honou?r|achievement|publication"),
)
SEPARATORS = (" \u00b7 ", " \\textperiodcentered{} ", " | ", " \u2022 ", ", ", "; ", " / ")
MIN_SUMMARY_CHARS = 20
MAX_SLOT_TEXT = 400

_NEWCOMMAND = re.compile(r"\\(?:re)?newcommand\*?\s*\{?\\([A-Za-z]+)\}?\s*(?:\[(\d)\])?\s*\{")
_MACRO = re.compile(r"\\([A-Za-z]+\*?)(?![A-Za-z@])")
_SKILL_LINE = re.compile(r"^(?P<lead>\s*(?:\\item\s*)?)\\textbf\{(?P<label>[^{}]*)\}\s*:?\s*(?P<rest>.*)$")
_EDGE_ENV = re.compile(r"^\s*\\begin\{[^}]*\}(?:\[[^\]]*\])?")
_TRAIL = re.compile(r"(?:\s|\\vspace\*?\{[^{}]*\}|\\end\{[^}]*\}|\\\\)+$")


class EditError(ValueError):
    """The edits cannot be applied to this slot map (unknown slot, non-contiguous entry reorder)."""


@dataclass(frozen=True)
class Slot:
    id: str
    kind: str  # summary | bullet | skills
    entry_id: str | None
    outer: tuple[int, int]
    inner: tuple[int, int]
    text: str  # plain-text projection (skills: items joined with ", ")
    label: str = ""
    items: tuple[str, ...] = ()
    sep: str = ", "


@dataclass(frozen=True)
class Entry:
    id: str
    section: str
    header: str
    bullets: tuple[Slot, ...]
    contiguous: bool


@dataclass(frozen=True)
class SlotMap:
    tex: str
    summary: Slot | None
    entries: tuple[Entry, ...]
    skills: tuple[Slot, ...]

    @property
    def bullet_slots(self) -> list[Slot]:
        return [b for e in self.entries for b in e.bullets]

    @property
    def all_slots(self) -> list[Slot]:
        return ([self.summary] if self.summary else []) + self.bullet_slots + list(self.skills)

    def slot(self, slot_id: str) -> Slot | None:
        return next((s for s in self.all_slots if s.id == slot_id), None)

    def entry(self, entry_id: str) -> Entry | None:
        return next((e for e in self.entries if e.id == entry_id), None)

    def entry_of(self, slot_id: str) -> Entry | None:
        return next((e for e in self.entries if any(b.id == slot_id for b in e.bullets)), None)


@dataclass(frozen=True)
class EntryEdits:
    """Final bullet list of one entry: (existing slot id or None for a new bullet, plain text), in output order."""

    bullets: tuple[tuple[str | None, str], ...]
    dropped: tuple[str, ...] = ()


@dataclass(frozen=True)
class Edits:
    summary: str | None = None
    skills: dict[str, tuple[str, ...]] = field(default_factory=dict)
    entries: dict[str, EntryEdits] = field(default_factory=dict)


def _classify(title: str) -> str:
    low = title.lower()
    for kind, pattern in SECTION_KINDS:
        if re.search(pattern, low):
            return kind
    return "other"


def _preamble_macros(masked: str) -> tuple[set[str], dict[str, int]]:
    items, headers = set(DEFAULT_ITEM_MACROS), dict(DEFAULT_HEADER_MACROS)
    pre = masked.split(r"\begin{document}", 1)[0]
    for m in _NEWCOMMAND.finditer(pre):
        name, argc = m.group(1), int(m.group(2) or 0)
        group = brace_group(pre, m.end() - 1)
        body = pre[group[0]:group[1]] if group else ""
        if argc == 1 and r"\item" in body:
            items.add(name)
        elif argc >= 2 and re.search(r"heading|entry|position", name, re.I) and name not in headers:
            headers[name] = argc
    return items, headers


@dataclass
class _Builder:
    masked: str
    tex: str
    item_macros: set[str]
    header_macros: dict[str, int]
    entries: list[dict] = field(default_factory=list)
    counters: dict[str, int] = field(default_factory=dict)
    skills: list[Slot] = field(default_factory=list)
    summary: Slot | None = None
    prefix: str = "s0"
    kind: str = "other"
    current: dict | None = None
    skills_n: int = 0

    def new_entry(self, header: str) -> dict:
        n = self.counters.get(self.prefix, 0)
        self.counters[self.prefix] = n + 1
        self.current = {"id": f"{self.prefix}-{n}", "section": self.kind, "header": header, "bullets": []}
        self.entries.append(self.current)
        return self.current

    def add_bullet(self, outer: tuple[int, int], inner: tuple[int, int]) -> None:
        entry = self.current or self.new_entry("")
        text = latex_to_text(self.tex[inner[0]:inner[1]])
        if not text:
            return
        slot_id = f"{entry['id']}-b{len(entry['bullets'])}"
        entry["bullets"].append(Slot(slot_id, "bullet", entry["id"], outer, inner, text))


def parse_slots(tex: str) -> SlotMap:
    """Parse `tex` (the user's file, LF or CRLF as stored) into a SlotMap. Never raises on odd input."""
    masked = mask_comments(tex)
    start = masked.find(r"\begin{document}")
    start = 0 if start == -1 else start + len(r"\begin{document}")
    end = masked.find(r"\end{document}")
    end = len(masked) if end == -1 else end
    items, headers = _preamble_macros(masked)
    b = _Builder(masked, tex, items, headers)
    pos, section_no = start, 0
    sections = [m for m in _MACRO.finditer(masked, start, end) if m.group(1) in SECTION_MACROS]
    bounds = {m.start(): (sections[i + 1].start() if i + 1 < len(sections) else end) for i, m in enumerate(sections)}
    while pos < end:
        m = _MACRO.search(masked, pos, end)
        if not m:
            break
        name, pos = m.group(1), m.end()
        if name in SECTION_MACROS:
            group = brace_group(masked, pos)
            title = latex_to_text(tex[group[0]:group[1]]) if group else ""
            pos = group[1] + 1 if group else pos
            section_no += 1
            b.kind = _classify(title)
            b.prefix = f"s{section_no}" if b.kind == "other" else b.kind
            b.current = None
            region = (pos, bounds[m.start()])
            if b.kind == "summary" and b.summary is None:
                b.summary = _summary_slot(masked, tex, region)
            elif b.kind == "skills":
                _skills_slots(b, region)
            if b.kind in {"summary", "skills"}:
                pos = region[1]
        elif name in headers:
            pos = _header(b, name, headers[name], pos)
        elif name in items:
            group = brace_group(masked, pos)
            if group:
                b.add_bullet((m.start(), group[1] + 1), group)
                pos = group[1] + 1
        elif name == "cvitem":
            g1 = brace_group(masked, pos)
            g2 = brace_group(masked, g1[1] + 1) if g1 else None
            if g2:
                b.add_bullet((m.start(), g2[1] + 1), g2)
                pos = g2[1] + 1
        elif name == "item":
            pos = _raw_item(b, m.start(), pos, end)
    entries = tuple(_freeze(e, tex) for e in b.entries if e["bullets"] or e["header"])
    return SlotMap(tex, b.summary, entries, tuple(b.skills))


def _header(b: _Builder, name: str, argc: int, pos: int) -> int:
    texts = []
    for _ in range(argc):
        group = brace_group(b.masked, pos)
        if not group:
            break
        inner = b.masked[group[0]:group[1]]
        if r"\item" in inner or any(f"\\{name}" in inner for name in b.item_macros):
            pos = group[0]  # the argument holds the entry's bullets: scan inside it
            break
        texts.append(latex_to_text(b.tex[group[0]:group[1]]))
        pos = group[1] + 1
    b.new_entry(" | ".join(t for t in texts if t))
    return pos


_BLOCKING = re.compile(r"\\(?:item|begin|section|resumeSubheading|resumeProjectHeading|cventry)(?![A-Za-z@])")


def _raw_item(b: _Builder, outer_start: int, pos: int, end: int) -> int:
    stop = end
    for m in re.finditer(r"\\(item|end|begin|section|cvsection|[A-Za-z]+)(?![A-Za-z@])", b.masked[pos:end]):
        n = m.group(1)
        if n in {"item", "end", "begin", "section", "cvsection"} or n in b.item_macros or n in b.header_macros:
            stop = pos + m.start()
            break
    region = b.masked[pos:stop]
    plain = re.sub(r"\\[A-Za-z]+\*?|[{}\s\\\[\]]", "", region)
    if not plain:
        return pos
    lead = len(region) - len(region.lstrip())
    inner = (pos + lead, pos + len(region.rstrip()))
    b.add_bullet((outer_start, inner[1]), inner)
    return stop


def _summary_slot(masked: str, tex: str, region: tuple[int, int]) -> Slot | None:
    lo, hi = region
    while True:
        m = _EDGE_ENV.match(masked[lo:hi])
        if not m:
            break
        lo += m.end()
    m = _TRAIL.search(masked[lo:hi])
    if m:
        hi = lo + m.start()
    chunk = masked[lo:hi]
    cv = re.match(r"\s*\\cvitem\s*", chunk)
    if cv:
        g1 = brace_group(masked, lo + cv.end())
        g2 = brace_group(masked, g1[1] + 1) if g1 else None
        if not g2:
            return None
        lo, hi = g2
        chunk = masked[lo:hi]
    if _BLOCKING.search(chunk):
        return None
    lo += len(chunk) - len(chunk.lstrip())
    hi = lo + len(chunk.strip())
    text = latex_to_text(tex[lo:hi])
    if len(text) < MIN_SUMMARY_CHARS:
        return None
    return Slot("summary-0", "summary", None, (lo, hi), (lo, hi), text)


def _split_outside_brackets(raw: str, sep: str) -> list[str]:
    """Split at `sep` except inside (...): `Transformers (BERT, ViT)` is one skill."""
    parts, depth, last, i = [], 0, 0, 0
    while i < len(raw):
        if raw.startswith(sep, i) and depth <= 0:
            parts.append(raw[last:i])
            i = last = i + len(sep)
            continue
        depth += {"(": 1, ")": -1}.get(raw[i], 0)
        i += 1
    return [*parts, raw[last:]]


def _split_items(raw: str) -> tuple[tuple[str, ...], str]:
    if raw.count("(") != raw.count(")"):
        split = str.split
    else:
        split = _split_outside_brackets
    counts = {s: len(split(raw, s)) for s in SEPARATORS}
    sep = max(SEPARATORS, key=lambda s: (counts[s], -SEPARATORS.index(s)))
    sep = sep if counts[sep] > 1 else ", "
    return tuple(p.strip() for p in split(raw, sep) if p.strip()), sep


def _skills_slots(b: _Builder, region: tuple[int, int]) -> None:
    offset = region[0]
    for line in b.masked[region[0]:region[1]].split("\n"):
        m = _SKILL_LINE.match(line)
        if m and m.group("rest").strip():
            rest = m.group("rest")
            trimmed = re.sub(r"(?:\s*\\\\)?\s*$", "", rest)
            lo = offset + m.start("rest") + (len(rest) - len(rest.lstrip()))
            hi = offset + m.start("rest") + len(trimmed)
            raw = b.tex[lo:hi]
            items, sep = _split_items(raw)
            if items and lo < hi:
                slot = Slot(f"skills-{b.skills_n}", "skills", None, (lo, hi), (lo, hi), ", ".join(latex_to_text(i) for i in items),
                            label=latex_to_text(m.group("label")), items=tuple(latex_to_text(i) for i in items), sep=sep)
                b.skills.append(slot)
                b.skills_n += 1
        offset += len(line) + 1


def _freeze(e: dict, tex: str) -> Entry:
    bullets = tuple(e["bullets"])
    contiguous = all(
        not tex[bullets[i].outer[1]:bullets[i + 1].outer[0]].strip() for i in range(len(bullets) - 1)
    )
    return Entry(e["id"], e["section"], e["header"], bullets, contiguous)


# --------------------------------------------------------------------------- deterministic renderer

def _bullet_text(tex: str, slot: Slot, text: str, force: bool = False) -> str:
    if text == slot.text and not force:
        return tex[slot.outer[0]:slot.outer[1]]
    return tex[slot.outer[0]:slot.inner[0]] + escape_latex(text) + tex[slot.inner[1]:slot.outer[1]]


def _entry_block(smap: SlotMap, entry: Entry, edits: EntryEdits) -> tuple[int, int, str]:
    tex, bullets = smap.tex, entry.bullets
    by_id = {b.id: b for b in bullets}
    dropped = set(edits.dropped)
    unknown = [sid for sid, _ in edits.bullets if sid is not None and sid not in by_id] + [d for d in dropped if d not in by_id]
    if unknown:
        raise EditError(f"unknown slot ids {unknown}")
    listed = [sid for sid, _ in edits.bullets if sid is not None]
    if len(set(listed)) != len(listed) or dropped & set(listed):
        raise EditError("duplicate or dropped-and-kept slot ids")
    order = list(edits.bullets) + [(b.id, b.text) for b in bullets if b.id not in listed and b.id not in dropped]
    block_start, block_end = bullets[0].outer[0], bullets[-1].outer[1]
    changed_structure = [sid for sid, _ in order] != [b.id for b in bullets]
    if not entry.contiguous and changed_structure:
        raise EditError(f"entry {entry.id} has other content between bullets: only in-place edits are possible")
    template = bullets[-1]
    if not entry.contiguous:
        pieces, cursor = [], block_start
        for b, (_sid, text) in zip(bullets, order, strict=True):
            pieces.append(tex[cursor:b.outer[0]])
            pieces.append(_bullet_text(tex, b, text))
            cursor = b.outer[1]
        return block_start, block_end, "".join(pieces)
    parts = [
        _bullet_text(tex, by_id[sid], text) if sid is not None else _bullet_text(tex, template, text, force=True)
        for sid, text in order
    ]
    gaps = [tex[bullets[i].outer[1]:bullets[i + 1].outer[0]] for i in range(len(bullets) - 1)] or ["\n"]
    out = []
    for k, piece in enumerate(parts):
        out.append(piece)
        if k < len(parts) - 1:
            out.append(gaps[min(k, len(gaps) - 1)])
    return block_start, block_end, "".join(out)


def apply_edits(smap: SlotMap, edits: Edits) -> str:
    """Substitute escaped text at slot positions. Deterministic: same inputs give the same bytes."""
    splices: list[tuple[int, int, str]] = []
    if edits.summary is not None:
        if smap.summary is None:
            raise EditError("this CV has no summary slot")
        if edits.summary != smap.summary.text:
            splices.append((*smap.summary.inner, escape_latex(edits.summary)))
    for slot_id, items in edits.skills.items():
        slot = next((s for s in smap.skills if s.id == slot_id), None)
        if slot is None:
            raise EditError(f"unknown skills slot {slot_id!r}")
        if tuple(items) != slot.items:
            splices.append((*slot.inner, slot.sep.join(escape_latex(i) for i in items)))
    for entry_id, entry_edits in edits.entries.items():
        entry = smap.entry(entry_id)
        if entry is None or not entry.bullets:
            raise EditError(f"unknown entry {entry_id!r}")
        start, end, block = _entry_block(smap, entry, entry_edits)
        if block != smap.tex[start:end]:
            splices.append((start, end, block))
    out = smap.tex
    for lo, hi, text in sorted(splices, key=lambda s: s[0], reverse=True):
        out = out[:lo] + text + out[hi:]
    return out


def payload_to_edits(smap: SlotMap, payload: TailoredCV) -> Edits:
    """Plain conversion of a (validated, gated) payload to Edits. Raises EditError on unknown ids."""
    entries: dict[str, EntryEdits] = {}
    for entry in payload.entries:
        entries[entry.entry_id] = EntryEdits(tuple((b.slot_id, b.text) for b in entry.bullets), tuple(entry.dropped_slot_ids))
    return Edits(
        summary=payload.summary.text if payload.summary else None,
        skills={s.slot_id: tuple(s.items) for s in payload.skills},
        entries=entries,
    )


def as_slot_text(text: str) -> str:
    """`text` spelled the way slots show it (plain hyphens and quotes). A model copies a fact with the typography of the
    user's CV, and a word-for-word copy must count as unchanged."""
    try:
        return latex_to_text(escape_latex(text))
    except UnrenderableText:
        return text  # the gate reports it


def in_slot_spelling(payload: TailoredCV) -> TailoredCV:
    def one(s: SlotText) -> SlotText:
        text = as_slot_text(s.text)
        return s.model_copy(update={"text": text if len(text) <= MAX_SLOT_TEXT else s.text})

    return TailoredCV(
        summary=one(payload.summary) if payload.summary else None,
        entries=[EntryEdit(entry_id=e.entry_id, bullets=[one(b) for b in e.bullets], dropped_slot_ids=list(e.dropped_slot_ids)) for e in payload.entries],
        skills=[SkillsEdit(slot_id=s.slot_id, items=[as_slot_text(i) for i in s.items]) for s in payload.skills],
    )


def without_longer_text(smap: SlotMap, payload: TailoredCV) -> TailoredCV:
    """The payload with every wording longer than its base text undone and added bullets removed: order and drops stay."""
    entries = []
    for entry in payload.entries:
        kept = []
        for b in entry.bullets:
            base = smap.slot(b.slot_id) if b.slot_id else None
            if base is not None:
                fits = len(b.text) <= len(base.text) or len(base.text) > MAX_SLOT_TEXT
                kept.append(b if fits else SlotText(slot_id=b.slot_id, text=base.text, fact_ids=b.fact_ids))
        entries.append(EntryEdit(entry_id=entry.entry_id, bullets=kept, dropped_slot_ids=list(entry.dropped_slot_ids)))
    summary = payload.summary
    if summary and smap.summary and len(summary.text) > len(smap.summary.text):
        summary = None
    return TailoredCV(summary=summary, entries=entries, skills=list(payload.skills))


def render_payload(smap: SlotMap, payload: TailoredCV) -> str:
    return apply_edits(smap, payload_to_edits(smap, payload))


def identity_payload(smap: SlotMap, fact_id: int) -> TailoredCV:
    """A payload that re-states every short-enough slot unchanged. Renders byte-equal to the base file."""
    summary = None
    if smap.summary and len(smap.summary.text) <= MAX_SLOT_TEXT:
        summary = SlotText(slot_id=smap.summary.id, text=smap.summary.text, fact_ids=[fact_id])
    entries = [
        EntryEdit(entry_id=e.id, bullets=[SlotText(slot_id=b.id, text=b.text, fact_ids=[fact_id]) for b in e.bullets
                                           if len(b.text) <= MAX_SLOT_TEXT])
        for e in smap.entries if e.bullets
    ]
    skills = [SkillsEdit(slot_id=s.id, items=list(s.items)) for s in smap.skills]
    return TailoredCV(summary=summary, entries=entries, skills=skills)
