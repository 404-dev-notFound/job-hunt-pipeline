"""Builds on a CV generated from facts: the PDF always comes out, it fits its page target, and tailoring really runs."""
import asyncio
from datetime import datetime, timezone

import pytest
from contracts.api_models import DocumentCreate
from contracts.ports import LLMError, RenderOutcome
from contracts.tables import create_test_engine

from jhp.cv.base_cv import GENERATED_BASE, page_target
from jhp.cv.bootstrap import COMPACT, STANDARD, bootstrap_base_tex
from jhp.cv.builder import CvPipeline
from jhp.cv.documents import BlobStore, DocumentStore
from jhp.cv.facts import FactStore
from jhp.cv.file_names import cv_file_stem
from jhp.cv.latex_text import latex_to_text
from jhp.cv.ports import JobContext
from jhp.cv.prompts import slots_block
from jhp.cv.slots import parse_slots
from tests.cv.alex_facts import alex_cards
from tests.cv.fakes import FakeJobs, FakeLLM, FakeProfile, FakeRender

NOW = datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc)
POSTING = "Contoso Labs hires an AI engineer for retrieval systems and document processing."
STALE = "\\documentclass{article}\n\\usepackage{lmodern}\n\\begin{document}\nold skeleton\n\\end{document}\n"


def rendered(pages_of=lambda tex: 1):
    """A render service that 'prints' the projected text of the file it was given."""
    def compile_(files):
        tex = files["main.tex"].decode()
        return RenderOutcome(ok=True, error_code=None, pages=pages_of(tex),
                             files={"cv.pdf": b"%PDF-1.5 " + tex.encode(), "text.txt": latex_to_text(tex.split(r"\begin{document}")[1]).encode()})
    return FakeRender(compile_outcome=compile_)


@pytest.fixture
def world(tmp_path):
    engine = create_test_engine(tmp_path / "t.sqlite")
    facts, docs, blobs = FactStore(engine), DocumentStore(engine, lambda: NOW), BlobStore(tmp_path / "d", tmp_path / "w")
    facts.add_many(alex_cards())
    path = f"{GENERATED_BASE}old-bootstrap.tex"
    sha, size = blobs.write(path, STALE.encode())
    base_id = docs.add(DocumentCreate(job_id=None, kind="base_cv_tex", path=path, sha256=sha, size=size, mime="application/x-tex"))
    return {"facts": facts, "docs": docs, "blobs": blobs, "base_id": base_id}


def pipeline(world, reply, render=None, **profile):
    jobs = FakeJobs({"J-0042": JobContext("J-0042", "Contoso Labs (jobs.contoso.example)", "AI Engineer / RAG", "Remote", POSTING)})
    prof = FakeProfile(**{"base_cv_document_id": world["base_id"], **profile})
    return CvPipeline(llm=FakeLLM({"tailor": reply}), render=render or rendered(), facts=world["facts"], docs=world["docs"], blobs=world["blobs"],
                      jobs=jobs, contexts=jobs, profile=prof, now=lambda: NOW)


def run(pipe, **options):
    return asyncio.run(pipe.build("J-0042", **options))


def codes(result):
    return {c.code for c in result.guard_report.checks}


def read(world, doc_id):
    return world["blobs"].read(world["docs"].get(doc_id).path).decode()


# Reorders the first job, drops a weak bullet, rewords one bullet with the fact behind it, reorders a skills line.
def good_reply(_request=None):
    b = parse_slots(bootstrap_base_tex(alex_cards())).entry("exp-0").bullets
    return {"summary": None, "skills": [{"slot_id": "skills-2", "items": ["Vector search", "Reranking", "RAG", "Embeddings", "Evaluation"]}],
            "entries": [{"entry_id": "exp-0", "dropped_slot_ids": [b[4].id], "bullets": [
                {"slot_id": b[1].id, "text": "Built a retrieval assistant with hybrid search and reranking over 1,200 policy pages, raising answer accuracy from 64% to 88%", "fact_ids": [8]},
                {"slot_id": b[0].id, "text": b[0].text, "fact_ids": [7]}]}]}


def test_tailoring_runs_on_a_generated_cv(world):
    result = run(pipeline(world, good_reply))
    assert not result.base_used and result.guard_report.ok and "slots_unsupported" not in codes(result)
    tex = read(world, result.tex_document_id)
    assert tex.index("Built a retrieval assistant with hybrid") < tex.index("Cut record-review time") and "on-call guide" not in tex
    assert "Vector search, Reranking, RAG" in tex and result.pdf_document_id is not None


def test_invented_text_is_blocked_and_the_base_pdf_is_delivered(world):
    slot = parse_slots(bootstrap_base_tex(alex_cards())).entry("exp-0").bullets[1].id
    reply = {"summary": None, "skills": [], "entries": [{"entry_id": "exp-0", "dropped_slot_ids": [], "bullets": [
        {"slot_id": slot, "text": "Led 40 engineers building retrieval on Kubernetes, lifting accuracy to 99%", "fact_ids": [8]}]}]}
    result = run(pipeline(world, reply))
    assert result.base_used and {"invented_metric", "invented_skill"} <= codes(result)
    assert result.pdf_document_id is not None and "Kubernetes" not in read(world, result.tex_document_id)


def test_an_achievement_cannot_be_cited_under_another_employer(world):
    slot = parse_slots(bootstrap_base_tex(alex_cards())).entry("exp-2").bullets[0].id
    reply = {"summary": None, "skills": [], "entries": [{"entry_id": "exp-2", "dropped_slot_ids": [], "bullets": [
        {"slot_id": slot, "text": "Built a retrieval assistant over 1,200 policy pages", "fact_ids": [8]}]}]}
    assert "fact_wrong_entry" in codes(run(pipeline(world, reply)))


def test_a_stale_generated_base_is_rebuilt_from_the_facts(world):
    pipe = pipeline(world, LLMError("overloaded"))
    result = run(pipe)
    assert result.base_used and result.pdf_document_id is not None
    base = pipe.profile.get().base_cv_document_id
    assert base != world["base_id"] and world["docs"].get(base).path.startswith(GENERATED_BASE)
    assert read(world, base) == bootstrap_base_tex(world["facts"].list()) == read(world, result.tex_document_id)
    run(pipe)
    assert pipe.profile.get().base_cv_document_id == base  # unchanged facts: no new file


def test_short_careers_get_the_layout_that_fits_one_page(world):
    result = run(pipeline(world, LLMError("overloaded"), rendered(lambda tex: 2 if "11pt" in tex else 1)))
    assert "10pt" in read(world, result.tex_document_id) and result.guard_report.pages == 1
    assert next(c for c in result.guard_report.checks if c.code == "page_count").severity == "info"
    result = run(pipeline(world, LLMError("overloaded"), rendered(lambda tex: 2)))  # nothing fits: the roomier layout, and say so
    page = next(c for c in result.guard_report.checks if c.code == "page_count")
    assert "11pt" in read(world, result.tex_document_id) and page.severity == "warn" and "target of 1" in page.message


def test_page_target_follows_experience_and_the_profile_cap():
    cards = alex_cards()
    assert page_target(cards, 2) == 1 and page_target(cards, 1) == 1
    senior = [c.model_copy(update={"data": {**c.data, "start_date": "Jan 2019"}}) if c.kind == "experience" else c for c in cards]
    assert page_target(senior, 2) == 2 and page_target([], 3) == 2


def test_tailored_wording_that_spills_onto_a_new_page_is_shortened(world):
    b = parse_slots(bootstrap_base_tex(alex_cards())).entry("exp-0").bullets
    longer = b[4].text + " and the retrieval assistant with hybrid search and reranking"
    reply = {"summary": None, "skills": [], "entries": [{"entry_id": "exp-0", "dropped_slot_ids": [], "bullets": [
        {"slot_id": b[4].id, "text": longer, "fact_ids": [11, 8]}, {"slot_id": b[0].id, "text": b[0].text, "fact_ids": [7]}]}]}
    result = run(pipeline(world, reply, rendered(lambda tex: 2 if "gateway and the retrieval" in tex else 1)))
    tex = read(world, result.tex_document_id)
    assert not result.base_used and result.guard_report.pages == 1 and "shortened_to_fit" in codes(result)
    assert tex.index("on-call guide") < tex.index("Cut record-review")


def test_a_user_file_that_does_not_compile_still_gives_a_pdf(world):
    sha, size = world["blobs"].write("blobs/cv/mine.tex", bootstrap_base_tex(alex_cards()).replace("Northwind", "MyOwnFile").encode())
    mine = world["docs"].add(DocumentCreate(job_id=None, kind="base_cv_tex", path="blobs/cv/mine.tex", sha256=sha, size=size, mime="application/x-tex"))
    good = rendered()

    def outcome(files):
        if b"MyOwnFile" in files["main.tex"]:
            return RenderOutcome(ok=False, error_code="latex_error", log_tail="! secret cv text")
        return good.compile_outcome(files)

    pipe = pipeline(world, good_reply, FakeRender(compile_outcome=outcome), base_cv_document_id=mine)
    result = run(pipe)
    failed = next(c for c in result.guard_report.checks if c.code == "base_compile_failed")
    assert result.pdf_document_id is not None and "latex_error" in failed.message and "secret" not in failed.message
    assert pipe.profile.get().base_cv_document_id == mine and pipe.llm.requests == []  # the user's file stays their base


def test_no_pdf_at_all_is_reported_never_silent(world):
    result = run(pipeline(world, good_reply, FakeRender(compile_outcome=lambda _f: RenderOutcome(ok=False, error_code="timeout"))))
    assert result.pdf_document_id is None and {"base_compile_failed", "no_pdf"} <= codes(result)


def test_rebuild_without_the_ai(world):
    pipe = pipeline(world, good_reply)
    result = run(pipe, tailor=False)
    assert result.base_used and result.pdf_document_id is not None and "not_tailored" in codes(result) and pipe.llm.requests == []


def test_documents_are_named_for_the_person_and_the_job(world):
    result = run(pipeline(world, good_reply))
    assert world["docs"].get(result.pdf_document_id).file_name == "Alex_Example_Contoso_Labs_AI_Engineer_RAG.pdf"
    assert world["docs"].get(result.tex_document_id).file_name == "Alex_Example_Contoso_Labs_AI_Engineer_RAG.tex"
    assert cv_file_stem("José Núñez", "../../etc", "\"x\"; rm -rf") == "Jose_Nunez_etc_x_rm_rf"
    assert cv_file_stem("", "", "") == "CV" and cv_file_stem("李", "Ü" * 200, "a b") == "U" * 40 + "_a_b"


def test_the_prompt_shows_which_fact_stands_behind_each_slot(world):
    pipe = pipeline(world, good_reply)
    run(pipe)
    prefix = "\n".join(pipe.llm.requests[0].prefix_blocks)
    assert "exp-0-b1 [fact 8]: Built a retrieval assistant" in prefix and '"entry": "Northwind"' in prefix


def test_densities_have_the_same_slots():
    a, b = (parse_slots(bootstrap_base_tex(alex_cards(), d)) for d in (STANDARD, COMPACT))
    assert [s.id for s in a.all_slots] == [s.id for s in b.all_slots]


def test_empty_edits_for_entries_without_bullets_are_ignored(world):
    """Real models list every entry, certifications included. That is no edit, and must not sink the rest of the reply."""
    reply = good_reply()
    reply["entries"] += [{"entry_id": e, "bullets": [], "dropped_slot_ids": []} for e in ("cert-0", "cert-1", "exp-1")]
    result = run(pipeline(world, reply))
    assert not result.base_used and "edit_failed" not in codes(result)


def test_a_word_for_word_copy_of_a_fact_with_typographic_dashes_is_unchanged(world):
    card = next(c for c in world["facts"].list() if c.id == 8)
    fancy = card.data["text"].replace("64% to 88%", "64%\u201388%") + " \u2014 the team\u2019s own set"
    world["facts"].save(card.model_copy(update={"data": {"text": fancy}, "source_quote": fancy}))
    b = parse_slots(bootstrap_base_tex(world["facts"].list())).entry("exp-0").bullets
    reply = {"summary": None, "skills": [], "entries": [{"entry_id": "exp-0", "dropped_slot_ids": [], "bullets": [
        {"slot_id": b[1].id, "text": fancy, "fact_ids": [8]}, {"slot_id": b[0].id, "text": b[0].text, "fact_ids": [7]}]}]}
    result = run(pipeline(world, reply))
    assert not result.base_used and result.fallbacks == 0 and "dash_character" not in codes(result)


def test_a_summary_nobody_asked_for_is_left_out(world):
    reply = {**good_reply(), "summary": {"slot_id": None, "text": "Seasoned leader of large teams.", "fact_ids": [7]}}
    pipe = pipeline(world, reply)
    result = run(pipe)
    assert not result.base_used and "summary_ignored" in codes(result) and "Seasoned" not in read(world, result.tex_document_id)
    assert "return null for summary" in "\n".join(pipe.llm.requests[0].prefix_blocks)


def test_a_slot_too_long_for_a_reply_says_how_to_keep_it():
    tex = bootstrap_base_tex(alex_cards()).replace("Wrote the on-call guide", "Wrote " + "a very long guide " * 30)
    block = slots_block(parse_slots(tex), alex_cards())
    assert "(over 400 characters: leave it out of the reply to keep it" in block and block.count("over 400") == 1


def test_a_new_bullet_under_an_entry_without_bullets_is_still_refused(world):
    reply = good_reply()
    reply["entries"].append({"entry_id": "cert-0", "dropped_slot_ids": [], "bullets": [{"slot_id": None, "text": "Built a retrieval assistant", "fact_ids": [8]}]})
    result = run(pipeline(world, reply))
    assert "bullet_fallback" in codes(result) and "cert-0-" not in read(world, result.tex_document_id)


def test_entries_without_bullets_are_not_offered_as_editable(world):
    pipe = pipeline(world, good_reply)
    run(pipe)
    prefix = "\n".join(pipe.llm.requests[0].prefix_blocks)
    assert "entry cert-0" not in prefix and "entry exp-0" in prefix
