"""Slot-level diff between the base and the tailored .tex (GET /api/jobs/{id}/cv/diff)."""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from difflib import SequenceMatcher

from contracts.api_models import CvChange
from contracts.models import GuardReport

from jhp.cv.slots import Slot, parse_slots

GROUNDED = "grounded"  # guard-report check: the facts an accepted rewording cites, keyed by its base slot
SAME_BULLET = 0.4  # at least this similar: a rewording of the old bullet, not another bullet


def facts_behind(report: GuardReport | None) -> dict[str, list[int]]:
    return {c.slot_id: [int(n) for n in re.findall(r"\d+", c.message)][:12] for c in (report.checks if report else []) if c.code == GROUNDED and c.slot_id}


def _pairs(old: Sequence[Slot], new: Sequence[Slot]) -> dict[str, Slot]:
    """Old slot id -> the new bullet that rewords it, best matches first."""
    scored = sorted(((SequenceMatcher(None, o.text, n.text, autojunk=False).ratio(), o.id, n) for o in old for n in new),
                    key=lambda s: s[0], reverse=True)
    found: dict[str, Slot] = {}
    for score, old_id, slot in scored:
        if score >= SAME_BULLET and old_id not in found and all(slot.id != s.id for s in found.values()):
            found[old_id] = slot
    return found


def compute_diff(base_tex: str, tailored_tex: str, facts: Mapping[str, list[int]] | None = None) -> list[CvChange]:
    """Slot-level changes between the base and tailored files (summary, bullets per entry, skills lines)."""
    facts = facts or {}
    base, new = parse_slots(base_tex), parse_slots(tailored_tex)
    changes: list[CvChange] = []
    if base.summary and new.summary and base.summary.text != new.summary.text:
        changes.append(CvChange(slot_id=base.summary.id, kind="summary", before=base.summary.text[:2000], after=new.summary.text[:2000],
                                fact_ids=facts.get(base.summary.id, [])))
    for old_entry in base.entries:
        fresh = new.entry(old_entry.id)
        if fresh is None:
            continue
        old_texts, new_texts = [b.text for b in old_entry.bullets], [b.text for b in fresh.bullets]
        gone, added = [b for b in old_entry.bullets if b.text not in new_texts], [b for b in fresh.bullets if b.text not in old_texts]
        reworded = _pairs(gone, added)
        for b in gone:
            after = reworded.get(b.id)
            changes.append(CvChange(slot_id=b.id, kind="bullet", before=b.text[:2000], after=after.text[:2000] if after else None,
                                    fact_ids=facts.get(b.id, []) if after else []))
        paired = {b.id for b in reworded.values()}
        changes.extend(CvChange(slot_id=b.id, kind="bullet", before=None, after=b.text[:2000]) for b in added if b.id not in paired)
    for old_skill in base.skills:
        fresh_skill = next((s for s in new.skills if s.id == old_skill.id), None)
        if fresh_skill and fresh_skill.items != old_skill.items:
            changes.append(CvChange(slot_id=old_skill.id, kind="skills", before=old_skill.text[:2000], after=fresh_skill.text[:2000]))
    return changes[:200]
