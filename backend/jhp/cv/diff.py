"""Slot-level diff between the base and the tailored .tex (GET /api/jobs/{id}/cv/diff)."""
from __future__ import annotations

from contracts.api_models import CvChange

from jhp.cv.slots import parse_slots


def compute_diff(base_tex: str, tailored_tex: str) -> list[CvChange]:
    """Slot-level changes between the base and tailored files (summary, bullets per entry, skills lines)."""
    base, new = parse_slots(base_tex), parse_slots(tailored_tex)
    changes: list[CvChange] = []
    if base.summary and new.summary and base.summary.text != new.summary.text:
        changes.append(CvChange(slot_id=base.summary.id, kind="summary", before=base.summary.text[:2000], after=new.summary.text[:2000]))
    for old_entry in base.entries:
        fresh = new.entry(old_entry.id)
        if fresh is None:
            continue
        old_texts, new_texts = [b.text for b in old_entry.bullets], [b.text for b in fresh.bullets]
        changes.extend(CvChange(slot_id=b.id, kind="bullet", before=b.text[:2000], after=None) for b in old_entry.bullets if b.text not in new_texts)
        changes.extend(CvChange(slot_id=b.id, kind="bullet", before=None, after=b.text[:2000]) for b in fresh.bullets if b.text not in old_texts)
    for old_skill in base.skills:
        fresh_skill = next((s for s in new.skills if s.id == old_skill.id), None)
        if fresh_skill and fresh_skill.items != old_skill.items:
            changes.append(CvChange(slot_id=old_skill.id, kind="skills", before=old_skill.text[:2000], after=fresh_skill.text[:2000]))
    return changes[:200]
