"""Fit a generated CV to its page target without changing any fact: no AI call, and nothing is ever reworded here.

The ladder, gentlest step first: the layouts of jhp.cv.bootstrap (spacing, margins, then text size), for a tailored CV
the shorter base wording, then one more item left out per step. Leaving out only deletes whole lines of the CV:

1. bullets, from the job or project that ended longest ago, its last bullet first. Every entry keeps one bullet, the
   latest job two. Bullets the AI placed for this job stay while another bullet can go.
2. the awards, then the certifications
3. for a tailored CV, the bullets the AI placed
4. skills lines, the last one first; one line always stays

Contact, summary, education and the heading of every job and project always stay. When even the last step is too long, the complete CV is kept.
"""
from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field

from contracts.models import FactCard, GuardCheck, RenderLimits, TailoredCV
from contracts.ports import RenderClient

from jhp.cv.bootstrap import DENSITIES, GeneratedCv, generate_cv, section_line
from jhp.cv.slots import Edits, EntryEdits, SlotMap, apply_edits, parse_slots, payload_to_edits, without_longer_text

RENDER_PAGES = 10  # the sidecar's own ceiling: a CV over the user's cap is still delivered, with a warning
KEPT_BULLETS, KEPT_BULLETS_LATEST = 1, 2
TRIMMED_SECTIONS = frozenset({"exp", "proj", "other"})  # slot sections whose bullets may go ("other": Additional Information)
OPTIONAL_SECTIONS = ("Awards", "Certifications")  # in the order they go
IDS_PER_CHECK = 25
LAST_LAYOUT = len(DENSITIES) - 1


def check(code: str, severity: str, message: str, slot_id: str | None = None) -> GuardCheck:
    return GuardCheck(code=code, severity=severity, message=message[:300], slot_id=slot_id)


@dataclass(frozen=True)
class Compiled:
    """A compile result as the render sidecar reports it: the PDF, its text layer (read in the sandbox) and page count."""

    pdf: bytes
    text: str
    pages: int


async def compile_tex(render: RenderClient, tex: str) -> tuple[Compiled | None, str]:
    """(result, '') or (None, machine code). The TeX log stays out: it quotes the CV."""
    outcome = await asyncio.to_thread(render.compile, {"main.tex": tex.encode("utf-8")}, RenderLimits(max_pages=RENDER_PAGES))
    pdf = outcome.files.get("cv.pdf") if outcome.ok else None
    if pdf is None:
        return None, outcome.error_code or "no_output"
    return Compiled(pdf, outcome.files.get("text.txt", b"").decode("utf-8", "replace"), outcome.pages or 0), ""


@dataclass(frozen=True)
class Cut:
    """One item to leave out: a bullet (by its place in the final order of its entry), a section or a skills line."""

    facts: tuple[int, ...]
    entry_id: str = ""
    position: int = 0
    slot_id: str | None = None
    section: str = ""


@dataclass(frozen=True)
class Step:
    layout: int
    payload: TailoredCV | None = None
    cuts: tuple[Cut, ...] = ()
    shorter: bool = False


@dataclass(frozen=True)
class Fitted:
    tex: str
    step: Step
    compiled: Compiled | None
    checks: list[GuardCheck] = field(default_factory=list)
    code: str = ""  # why nothing compiled


def generate_all(cards: Sequence[FactCard]) -> tuple[GeneratedCv, ...]:
    """The complete CV in every layout. They differ in the preamble only, so their slots are the same."""
    return tuple(generate_cv(cards, d) for d in DENSITIES)


# --------------------------------------------------------------------------- what may be left out, in which order

def _sources(cv: GeneratedCv, smap: SlotMap, start: int) -> tuple[int, ...]:
    line_start = smap.tex.rfind("\n", 0, start) + 1
    return cv.sources.get(smap.tex[line_start:smap.tex.find("\n", start)], ())


def _bullet_cuts(cv: GeneratedCv, smap: SlotMap, payload: TailoredCV | None) -> tuple[list[Cut], list[Cut]]:
    """(bullets nobody chose, bullets the AI placed for this job), each in the order they go."""
    placed = {e.entry_id: e for e in payload.entries} if payload else {}
    entries = [e for e in smap.entries if e.section in TRIMMED_SECTIONS and e.bullets]
    age = {e.id: cv.recency.get(e.id, -1) for e in entries}
    latest = max((i for i in cv.recency if i.startswith("exp-")), key=lambda i: cv.recency[i], default=None)
    spare, chosen = [], []
    for entry in sorted(reversed(entries), key=lambda e: age[e.id]):  # stable: of two equally old entries the lower one goes first
        edit = placed.get(entry.id)
        listed = [(b.slot_id, tuple(b.fact_ids)) for b in edit.bullets] if edit else []
        taken = {sid for sid, _ in listed} | set(edit.dropped_slot_ids if edit else ())
        order = listed + [(b.id, _sources(cv, smap, b.outer[0])) for b in entry.bullets if b.id not in taken]
        keep = KEPT_BULLETS_LATEST if entry.id == latest else KEPT_BULLETS
        for position in range(len(order) - 1, keep - 1, -1):
            slot_id, facts = order[position]
            (chosen if position < len(listed) else spare).append(Cut(facts, entry.id, position, slot_id))
    return spare, chosen


def cut_order(cv: GeneratedCv, payload: TailoredCV | None = None) -> list[Cut]:
    smap = parse_slots(cv.tex)
    spare, chosen = _bullet_cuts(cv, smap, payload)
    lines = set(cv.tex.split("\n"))
    sections = [Cut(cv.sources.get(section_line(t), ()), section=t) for t in OPTIONAL_SECTIONS if section_line(t) in lines]
    skills = [Cut(_sources(cv, smap, s.inner[0]), slot_id=s.id) for s in reversed(smap.skills[1:])]
    return [*spare, *sections, *chosen, *skills]


# --------------------------------------------------------------------------- one step -> .tex

def _without_bullets(edits: Edits, cuts: Sequence[Cut]) -> Edits:
    entries = dict(edits.entries)
    for entry_id in {c.entry_id for c in cuts if c.entry_id}:
        old = entries.get(entry_id, EntryEdits(()))
        gone = [c for c in cuts if c.entry_id == entry_id]
        positions = {c.position for c in gone}
        kept = tuple(b for i, b in enumerate(old.bullets) if i not in positions)
        entries[entry_id] = EntryEdits(kept, (*old.dropped, *(c.slot_id for c in gone if c.slot_id)))
    return Edits(edits.summary, edits.skills, entries)


def _without_section(tex: str, title: str) -> str:
    start = tex.index(f"\n{section_line(title)}\n") + 1
    ends = [i for mark in ("\n\\section*{", "\n\\end{document}") if (i := tex.find(mark, start)) != -1]
    return tex[:start] + tex[min(ends) + 1:]


def _without_skills(tex: str, slot_ids: set[str]) -> str:
    for slot in reversed([s for s in parse_slots(tex).skills if s.id in slot_ids]):
        start = tex.rfind("\n", 0, slot.inner[0]) + 1
        tex = tex[:start] + tex[tex.index("\n", start) + 1:]
    return tex


def render_step(versions: Sequence[GeneratedCv], step: Step) -> str:
    """The .tex of one step. Deterministic: the same facts and the same step give the same bytes."""
    smap = parse_slots(versions[step.layout].tex)
    edits = payload_to_edits(smap, step.payload) if step.payload else Edits()
    tex = apply_edits(smap, _without_bullets(edits, step.cuts))
    tex = _without_skills(tex, {c.slot_id for c in step.cuts if c.slot_id and not c.entry_id})
    for cut in step.cuts:
        if cut.section:
            tex = _without_section(tex, cut.section)
    return tex


def ladder(versions: Sequence[GeneratedCv], payload: TailoredCV | None = None) -> list[Step]:
    steps = [Step(i, payload) for i in range(len(versions))]
    if payload is not None:
        shorter = without_longer_text(parse_slots(versions[0].tex), payload)
        if shorter != payload:
            payload = shorter
            steps.append(Step(LAST_LAYOUT, payload, shorter=True))
    cuts = cut_order(versions[0], payload)
    return steps + [Step(LAST_LAYOUT, payload, tuple(cuts[:n]), steps[-1].shorter) for n in range(1, len(cuts) + 1)]


# --------------------------------------------------------------------------- the search

async def fit(render: RenderClient, versions: Sequence[GeneratedCv], target: int, payload: TailoredCV | None = None, start: int = 0) -> Fitted:
    """The first step of the ladder that fits `target` pages. Every step is shorter than the one before, so the steps in
    between are found by halving: some six compiles instead of up to forty. `start` is only a guess that saves compiles."""
    steps = ladder(versions, payload)
    done: dict[int, tuple[Compiled | None, str]] = {}

    async def fits(i: int) -> bool:
        if i not in done:
            done[i] = await compile_tex(render, render_step(versions, steps[i]))
        compiled = done[i][0]
        return compiled is not None and compiled.pages <= target

    low, high = -1, len(steps)  # low: known too long; high: known to fit
    for i in (start, start - 1, 0, LAST_LAYOUT, len(steps) - 1):
        if i == len(steps) - 1 and high == len(steps) and 0 in done and LAST_LAYOUT in done and not (done[0][0] or done[LAST_LAYOUT][0]):
            break  # nothing compiles: more tries would only wait for more timeouts
        if low < i < high:
            low, high = (low, i) if await fits(i) else (i, high)
    if high == len(steps):
        return await _complete(render, versions, steps, done, target)
    while high - low > 1:
        middle = (low + high) // 2
        low, high = (low, middle) if await fits(middle) else (middle, high)
    return Fitted(render_step(versions, steps[high]), steps[high], done[high][0], _report(steps[high], target))


async def _complete(render, versions, steps: list[Step], done: dict, target: int) -> Fitted:
    """Nothing fits: leaving facts out gains nothing, so keep them all, in the roomiest layout with the fewest pages."""
    for i in (0, LAST_LAYOUT):
        if i not in done:
            done[i] = await compile_tex(render, render_step(versions, steps[i]))
    made = [(done[i][0].pages, i) for i in (0, LAST_LAYOUT) if done[i][0]]
    best = min(made)[1] if made else 0
    note = check("fit_failed", "warn", f"the CV does not fit {_pages(target)} even with less important facts left out, so all of them were kept")
    return Fitted(render_step(versions, steps[best]), steps[best], done[best][0], [note] if made else [], done[best][1])


def _pages(n: int) -> str:
    return "one page" if n == 1 else f"{n} pages"


def _report(step: Step, target: int) -> list[GuardCheck]:
    out = []
    if step.layout:
        out.append(check("fit_layout", "info", f"layout changed to fit {_pages(target)}: {', '.join(DENSITIES[1:step.layout + 1])}"))
    if step.shorter:
        out.append(check("shortened_to_fit", "info", "longer wording was left out to keep the page count"))
    ids = [f"#{i}" for i in dict.fromkeys(i for c in step.cuts for i in c.facts)]
    for n in range(0, len(ids), IDS_PER_CHECK):
        out.append(check("left_out_to_fit", "warn", f"left out to fit {_pages(target)}: facts {', '.join(ids[n:n + IDS_PER_CHECK])}"))
    return out
