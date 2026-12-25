"""Whole builds of a CV that is too long: the page target, the opt-out, the report, the diff, and one slow run with real TeX."""
import asyncio
import importlib.util
import re
import shutil
import sys
from pathlib import Path

import pytest
from contracts import tables
from contracts.ports import RenderOutcome

from jhp.cv.base_cv import page_target
from jhp.cv.bootstrap import bootstrap_base_tex
from jhp.cv.diff import compute_diff
from jhp.cv.latex_text import latex_to_text
from jhp.cv.regenerate import main
from jhp.cv.render_client import SpoolRenderClient
from jhp.cv.slots import parse_slots
from tests.cv.alex_facts import alex_cards, alex_long_cards
from tests.cv.fakes import FakeRender
from tests.cv.test_builder_generated import codes, pipeline, read, run, world

__all__ = ["world"]
RENDER_DIR = Path(__file__).resolve().parents[3] / "render"
CHARS_PER_PAGE = 5400


def by_length(limit=CHARS_PER_PAGE):
    """Pages follow the length of the text, so leaving something out really is what makes it fit."""
    def compile_(files):
        text = latex_to_text(files["main.tex"].decode().split(r"\begin{document}")[1])
        return RenderOutcome(ok=True, error_code=None, pages=1 + len(text) // limit, files={"cv.pdf": b"%PDF-1.5", "text.txt": text.encode()})
    return FakeRender(compile_outcome=compile_)


@pytest.fixture
def long_world(world):
    for card in alex_long_cards():
        world["facts"].save(card)
    return world


def left_out(result):
    return {int(n) for c in result.guard_report.checks if c.code == "left_out_to_fit" for n in re.findall(r"#(\d+)", c.message)}


def reply(_request=None):
    b = parse_slots(bootstrap_base_tex(alex_long_cards())).entry("exp-2").bullets
    return {"summary": None, "skills": [], "entries": [{"entry_id": "exp-2", "dropped_slot_ids": [], "bullets": [
        {"slot_id": s.id, "text": s.text, "fact_ids": [n]} for s, n in ((b[2], 21), (b[0], 19))]}]}


def test_a_long_base_cv_is_cut_to_one_page_and_the_stored_base_stays_complete(long_world):
    pipe = pipeline(long_world, reply, by_length())
    result = run(pipe, tailor=False)
    tex, gone = read(long_world, result.tex_document_id), left_out(result)
    assert result.guard_report.pages == 1 and gone
    for card in alex_long_cards():
        if card.kind == "bullet":
            assert (latex_to_text(card.data["text"]) in latex_to_text(tex)) == (card.id not in gone), card.id
    assert read(long_world, pipe.profile.get().base_cv_document_id) == bootstrap_base_tex(alex_long_cards())
    tries = len(pipe.render.compiled)
    assert read(long_world, run(pipe, tailor=False).tex_document_id) == tex and len(pipe.render.compiled) == tries  # next job: no new search


def test_a_tailored_cv_is_fitted_from_all_facts_and_keeps_what_the_ai_chose(long_world):
    result = run(pipeline(long_world, reply, by_length()))
    tex, gone = read(long_world, result.tex_document_id), left_out(result)
    assert not result.base_used and result.guard_report.pages == 1 and 20 in gone and not gone & {19, 21}
    assert [b.text[:9] for b in parse_slots(tex).entry("exp-2").bullets] == ["Automated", "Analysed "]
    changes = compute_diff(bootstrap_base_tex(alex_long_cards()), tex)
    assert changes and all(c.after is None for c in changes)  # the CV page shows them as left out, never as new claims


def test_a_rejected_tailoring_reports_only_the_cuts_of_the_base(long_world):
    render = by_length()
    plain = render.compile_outcome

    def outcome(files):
        made = plain(files)
        tex = files["main.tex"].decode()
        first = tex.find("Automated weekly") < tex.find("Analysed 2 TB") and "Automated weekly" in tex
        return RenderOutcome(ok=True, error_code=None, pages=made.pages, files={**made.files, "text.txt": b"x"}) if first else made

    render.compile_outcome = outcome
    result = run(pipeline(long_world, reply, render))
    base = run(pipeline(long_world, reply, by_length()), tailor=False)
    assert result.base_used and "ats_no_text" in codes(result) and left_out(result) == left_out(base)


def test_two_pages_on_request(long_world):
    assert [page_target(alex_cards(), n) for n in (1, 2, 3, 4)] == [1, 1, 2, 2]  # 2 is what every profile stores by default
    result = run(pipeline(long_world, reply, by_length(), max_cv_pages=3), tailor=False)
    assert result.guard_report.pages == 2 and not left_out(result)
    assert read(long_world, result.tex_document_id) == bootstrap_base_tex(alex_long_cards())


def test_regenerate_fits_a_prepared_job_again(long_world, capsys):
    engine = long_world["facts"]._engine
    with engine.begin() as conn:
        conn.execute(tables.jobs.insert().values(job_id="J-0042", company="Contoso", role="Engineer", status="Ready to review",
                                                 prepared_at="2026-12-01", created_at="2026-12-01T00:00:00+00:00"))
    assert main([], wire=lambda: (engine, pipeline(long_world, reply, by_length()), lambda _job: None)) == 0
    assert capsys.readouterr().out == "J-0042: base_used, PDF ready (1 page)\n"


# -- real TeX ----------------------------------------------------------------------------------------

def sidecar(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(RENDER_DIR))
    spec = importlib.util.spec_from_file_location("render_watcher_fit", RENDER_DIR / "watcher.py")
    watcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(watcher)
    sys.modules.pop("texpolicy", None)
    spool = tmp_path / "spool"
    watcher.prepare_spool(spool)
    return SpoolRenderClient(spool, sleep=lambda _s: watcher.process_pending(spool), wait_s=300)


def words(text):
    return re.sub(r"[^a-z0-9%]+", "", text.lower())


def unexplained(text):
    """What is left of the page after every fact value, section title and label is struck out: invented text, if any."""
    values = [str(v) for c in alex_long_cards() for value in c.data.values() for v in (value if isinstance(value, list) else [value])]
    smap = parse_slots(bootstrap_base_tex(alex_long_cards()))
    labels = ["CGPA", *(s.label for s in smap.skills)]
    titles = ["Education", "Experience", "Projects", "Technical Skills", "Certifications", "Awards"]
    left = words(text)
    for known in sorted({words(v) for v in values} | {words(", ".join(s.items)) for s in smap.skills}, key=len, reverse=True):
        left = left.replace(known, "|") if len(known) > 3 else left
    for known in sorted({words(v) for v in [*labels, *titles, *values]}, key=len, reverse=True):
        left = left.replace(known, "|")
    return left.replace("|", "")


def test_the_check_for_invented_text_finds_it():
    text = "Experience\nAI Engineer Northwind Jun 2026 - Nov 2026\n" + alex_long_cards()[6].data["text"] + "\nTechnical Skills\nLanguages: Python, SQL, C++, Bash"
    assert unexplained(text) == "" and unexplained(text + " Led 40 engineers") != ""


needs_tex = pytest.mark.skipif(not (shutil.which("latexmk") and shutil.which("pdflatex")), reason="latexmk/pdflatex not installed")


@pytest.mark.slow
@needs_tex
def test_real_tex_a_cv_of_usual_length_loses_nothing(world, tmp_path, monkeypatch):
    result = run(pipeline(world, reply, sidecar(tmp_path, monkeypatch)), tailor=False)
    assert result.guard_report.pages == 1 and not left_out(result)


@pytest.mark.slow
@needs_tex
@pytest.mark.parametrize("tailor", [False, True])
def test_real_tex_one_page_nothing_invented_same_result_twice(long_world, tmp_path, monkeypatch, tailor):
    render = sidecar(tmp_path, monkeypatch)
    result = run(pipeline(long_world, reply, render), tailor=tailor)
    assert result.guard_report.pages == 1 and result.base_used is not tailor
    gone = left_out(result)
    assert gone
    pdf = long_world["blobs"].read(long_world["docs"].get(result.pdf_document_id).path)
    text = render.extract("cv.pdf", pdf)
    assert unexplained(text) == ""
    for card in alex_long_cards():
        if card.kind == "bullet":
            assert (words(card.data["text"]) in words(text)) == (card.id not in gone), card.id
        elif card.kind in ("experience", "education", "project"):
            assert words(next(iter(card.data.values()))) in words(text)
    again = run(pipeline(long_world, reply, render), tailor=tailor)
    assert read(long_world, again.tex_document_id) == read(long_world, result.tex_document_id)
    assert render.extract("cv.pdf", long_world["blobs"].read(long_world["docs"].get(again.pdf_document_id).path)) == text
