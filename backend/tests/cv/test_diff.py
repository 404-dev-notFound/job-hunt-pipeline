"""What the CV page shows for a tailored CV: one row per change, with the facts behind it."""
import asyncio
import json

from jhp.cv.bootstrap import bootstrap_base_tex
from jhp.cv.diff import compute_diff, facts_behind
from jhp.cv.slots import parse_slots
from tests.cv.alex_facts import alex_cards
from tests.cv.test_builder_generated import good_reply, pipeline, read, world

__all__ = ["world"]


def test_a_rewording_is_one_change_with_its_facts_and_a_drop_is_a_removal(world):
    result = asyncio.run(pipeline(world, good_reply).build("J-0042"))
    base = bootstrap_base_tex(alex_cards())
    changes = compute_diff(base, read(world, result.tex_document_id), facts_behind(result.guard_report))
    by_slot = {(c.slot_id, c.after is None): c for c in changes}
    reworded, dropped = by_slot[("exp-0-b1", False)], by_slot[("exp-0-b4", True)]
    assert reworded.before.startswith("Built a retrieval assistant over") and reworded.after.startswith("Built a retrieval assistant with")
    assert reworded.fact_ids == [8] and dropped.after is None and len(changes) == 3  # and the skills line
    assert json.loads(result.guard_report.model_dump_json())


def test_unrelated_texts_are_not_shown_as_one_rewording():
    base = bootstrap_base_tex(alex_cards())
    old = parse_slots(base).entry("exp-0").bullets[4].text
    changes = compute_diff(base, base.replace(old, "Presented quarterly numbers for finance"))
    assert [(c.before is None, c.after is None) for c in changes] == [(False, True), (True, False)]
