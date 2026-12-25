"""The ladder that fits a generated CV to its page target: which step, what is left out, and that nothing is reworded."""
import asyncio
import re

import pytest
from contracts.models import TailoredCV
from contracts.ports import RenderOutcome

from jhp.cv.bootstrap import _LAYOUT, COMPACT, DENSITIES
from jhp.cv.fact_groups import ONGOING, recency
from jhp.cv.fit import LAST_LAYOUT, Step, cut_order, fit, generate_all, ladder, render_step
from jhp.cv.latex_policy import scan_tex
from jhp.cv.slots import parse_slots
from tests.cv.alex_facts import alex_cards, alex_long_cards
from tests.cv.fakes import FakeRender

CARDS = alex_long_cards()
VERSIONS = generate_all(CARDS)


def fits_from(first, payload=None, pages=2, versions=VERSIONS):
    """A render service for which every step before `first` has `pages` pages and the rest one."""
    short = {render_step(versions, s) for s in ladder(versions, payload)[first:]}

    def compile_(files):
        n = 1 if files["main.tex"].decode() in short else pages
        return RenderOutcome(ok=True, error_code=None, pages=n, files={"cv.pdf": b"%PDF-1.5", "text.txt": b"text"})
    return FakeRender(compile_outcome=compile_)


def run(render, target=1, payload=None, start=0, versions=VERSIONS):
    return asyncio.run(fit(render, versions, target, payload, start))


def body(tex):
    return tex.split(r"\begin{document}", 1)[1].split("\n")


def is_excerpt(part, whole):
    lines = iter(whole)
    return all(line in lines for line in part)


def message(fitted, code):
    return " ".join(c.message for c in fitted.checks if c.code == code)


def fact(card_id):
    return next(c for c in CARDS if c.id == card_id)


# -- the search ------------------------------------------------------------------------------------

def test_a_cv_that_fits_is_left_alone():
    render = fits_from(0)
    fitted = run(render)
    assert fitted.tex == VERSIONS[0].tex and fitted.checks == [] and len(render.compiled) == 1


@pytest.mark.parametrize("first", range(len(ladder(VERSIONS))))
def test_the_first_step_that_fits_is_taken_and_no_later_one(first):
    steps = ladder(VERSIONS)
    for start in (0, LAST_LAYOUT):
        render = fits_from(first)
        fitted = run(render, start=start)
        assert fitted.step == steps[first] and fitted.compiled.pages == 1 and len(render.compiled) <= 9


def test_layout_steps_come_first_and_drop_nothing():
    fitted = run(fits_from(3))
    assert fitted.step == Step(3) and message(fitted, "left_out_to_fit") == ""
    assert message(fitted, "fit_layout") == "layout changed to fit one page: tighter spacing, narrow margins, 10.5pt text"
    assert body(fitted.tex) == body(VERSIONS[0].tex)


def test_what_is_left_out_is_named_in_the_report():
    fitted = run(fits_from(LAST_LAYOUT + 3))
    ids = [i for c in cut_order(VERSIONS[0])[:3] for i in c.facts]
    assert len(ids) == 3 and message(fitted, "left_out_to_fit") == "left out to fit one page: facts " + ", ".join(f"#{i}" for i in ids)
    for i in ids:
        assert parse_slots(VERSIONS[0].tex).tex.count(fact(i).data["text"][:30]) == 1 and fact(i).data["text"][:30] not in fitted.tex


def test_a_long_list_of_ids_is_not_cut_short():
    fitted = run(fits_from(len(ladder(VERSIONS)) - 1))
    checks = [c for c in fitted.checks if c.code == "left_out_to_fit"]
    named = {int(n) for c in checks for n in re.findall(r"#(\d+)", c.message)}
    assert named == {i for c in cut_order(VERSIONS[0]) for i in c.facts} and all(len(c.message) < 300 for c in checks)


def test_when_nothing_fits_every_fact_is_kept_and_the_report_says_so():
    fitted = run(fits_from(len(ladder(VERSIONS))))
    assert fitted.tex == VERSIONS[0].tex and fitted.compiled.pages == 2 and message(fitted, "left_out_to_fit") == ""
    assert "does not fit one page" in message(fitted, "fit_failed")


def test_a_cv_that_never_compiles_stops_early():
    render = FakeRender(compile_outcome=lambda _f: RenderOutcome(ok=False, error_code="timeout"))
    fitted = run(render)
    assert fitted.compiled is None and fitted.code == "timeout" and len(render.compiled) == 2


# -- the order -------------------------------------------------------------------------------------

def test_oldest_entries_lose_their_last_bullets_first_and_sections_go_last():
    cuts = cut_order(VERSIONS[0])
    assert [c.entry_id for c in cuts if c.entry_id] == ["proj-1"] + ["exp-2"] * 2 + ["proj-0"] * 3 + ["exp-1"] * 4 + ["exp-0"] * 3
    assert [c.position for c in cuts if c.entry_id == "exp-1"] == [4, 3, 2, 1]
    assert [c.section or c.slot_id for c in cuts if not c.entry_id] == ["Awards", "Certifications", *(f"skills-{n}" for n in (5, 4, 3, 2, 1))]
    assert cuts.index(next(c for c in cuts if c.section)) == 13


def test_the_last_step_keeps_contact_education_and_every_job_and_project():
    tex = render_step(VERSIONS, ladder(VERSIONS)[-1])
    smap = parse_slots(tex)
    before = parse_slots(VERSIONS[0].tex)
    kept = [e.header for e in before.entries if e.section in ("exp", "edu", "proj")]
    assert [e.header for e in smap.entries] == kept
    assert {e.id: len(e.bullets) for e in smap.entries} == {"edu-0": 1, "exp-0": 2, "exp-1": 1, "exp-2": 1, "proj-0": 1, "proj-1": 1, "proj-2": 1}
    assert len(smap.skills) == 1 and "alex.example@example.com" in tex and scan_tex(tex) == []


def test_every_step_only_deletes_lines_and_is_shorter_than_the_one_before():
    steps = ladder(VERSIONS)
    full = body(VERSIONS[0].tex)
    texts = [body(render_step(VERSIONS, s)) for s in steps]
    assert all(is_excerpt(t, full) for t in texts)
    trimmed = texts[LAST_LAYOUT:]
    assert all(len(b) < len(a) and is_excerpt(b, a) for a, b in zip(trimmed, trimmed[1:], strict=False))


def test_layouts_stay_readable():
    for name in DENSITIES:
        layout = _LAYOUT[name]
        assert float(layout["MARGIN"].removesuffix("in")) >= 0.5 and int(layout["SIZE"].removesuffix("pt")) >= 10
        assert layout["NOTE"] == (r"\small" if layout["SIZE"] == "11pt" else r"\normalsize")  # \small is 10pt only next to 11pt
    assert DENSITIES[-1] == COMPACT


def test_recency_reads_the_usual_date_spellings():
    job = next(c for c in alex_cards() if c.kind == "experience")

    def of(**data):
        return recency(job.model_copy(update={"data": data}))

    assert of(start="2024-03", end=None) == of(period="Jan 2020 - Present") == ONGOING
    assert of(start="Jan 2024", end="Mar 2025") == of(date="2025-03") == of(dates="Jan 2020 - March 2025") == 2025 * 12 + 2
    assert of(year=2025) == 2025 * 12 and of(role="x") == -1


# -- tailored CVs ----------------------------------------------------------------------------------

def tailored():
    smap = parse_slots(VERSIONS[0].tex)
    b = smap.entry("exp-1").bullets
    return TailoredCV.model_validate({"summary": None, "skills": [], "entries": [{"entry_id": "exp-1", "dropped_slot_ids": [b[0].id], "bullets": [
        {"slot_id": b[4].id, "text": b[4].text, "fact_ids": [17]}, {"slot_id": b[3].id, "text": b[3].text, "fact_ids": [16]},
        {"slot_id": None, "text": "Trained a layout classifier", "fact_ids": [14, 15]}]}]})


def test_bullets_chosen_for_the_job_outlast_the_others_and_the_awards():
    cuts = cut_order(VERSIONS[0], tailored())
    mine = [(c.position, c.facts) for c in cuts if c.entry_id == "exp-1"]
    assert mine == [(4, (15,)), (3, (14,)), (2, (14, 15)), (1, (16,))]  # the two nobody listed first, then the AI's own order from the end
    order = [c.section or (c.entry_id, c.position) for c in cuts]
    assert order.index(("exp-1", 3)) < order.index("Certifications") < order.index(("exp-1", 2))


def test_a_tailored_cv_keeps_its_order_and_names_what_it_left_out():
    payload = tailored()
    steps = ladder(VERSIONS, payload)
    tex = render_step(VERSIONS, steps[-1])
    assert [b.text for b in parse_slots(tex).entry("exp-1").bullets] == [payload.entries[0].bullets[0].text]
    assert all(is_excerpt(body(render_step(VERSIONS, s)), body(render_step(VERSIONS, steps[0]))) for s in steps if not s.shorter)
