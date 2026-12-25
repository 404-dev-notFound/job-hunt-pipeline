import asyncio
from datetime import datetime, timezone

import pytest
from contracts.api_models import DocumentCreate
from contracts.ports import LLMError
from contracts.tables import create_test_engine

from jhp.cv.documents import BlobStore, DocumentStore
from jhp.cv.facts import FactStore
from jhp.cv.parse import CvParser, ParseFailed, chunk_text
from jhp.llm.errors import ProviderError
from tests.cv.fakes import FakeLLM, FakeRender
from tests.cv.sample_tex import sample_cv
from tests.cv.pairs import pairs

NOW = datetime(2026, 12, 9, tzinfo=timezone.utc)
PDF_TEXT = "Alex Rivera\nData Engineer, Northwind Freight Ltd, Jan 2022 - present\nAirflow, Kafka, PostgreSQL experience in logistics.\n"
GOOD = {"facts": [
    {"kind": "skill", "data": pairs({"name": "Kafka"}), "source_quote": "Kafka"},
    {"kind": "skill", "data": pairs({"name": "Rust"}), "source_quote": "Rust expert"},
]}


@pytest.fixture
def env(tmp_path):
    engine = create_test_engine(tmp_path / "t.sqlite")
    return {"facts": FactStore(engine), "docs": DocumentStore(engine, lambda: NOW), "blobs": BlobStore(tmp_path / "d", tmp_path / "w")}


def upload(env, name, data, kind):
    path = f"blobs/cv/{name}"
    sha, size = env["blobs"].write(path, data)
    return env["docs"].add(DocumentCreate(job_id=None, kind=kind, path=path, sha256=sha, size=size, mime="application/octet-stream"))


def parser(env, llm, render=None):
    return CvParser(llm=llm, render=render or FakeRender(PDF_TEXT), **env)


def run(coro):
    return asyncio.run(coro)


def test_pdf_upload_parses_into_unverified_cards(env):
    doc = upload(env, "cv.pdf", b"%PDF-1.5", "cv_upload")
    added = run(parser(env, FakeLLM({"parse_cv": GOOD})).parse_document(doc))
    cards = {c.data["name"]: c for c in env["facts"].list()}
    assert added == 2 and cards["Kafka"].provenance == "cv_quote" and cards["Rust"].provenance == "derived_unverified"
    assert all(c.status == "unverified" and c.source_document_id == doc for c in cards.values())


def test_tex_upload_adds_bullet_cards_and_sends_text_as_untrusted(env):
    doc = upload(env, "base.tex", sample_cv().encode(), "base_cv_tex")
    llm = FakeLLM({"parse_cv": {"facts": [{"kind": "skill", "data": pairs({"name": "Airflow"}), "source_quote": "Airflow"}]}})
    run(parser(env, llm).parse_document(doc))
    kinds = [c.kind for c in env["facts"].list()]
    assert kinds.count("bullet") == 6 and "skill" in kinds
    request = llm.requests[0]
    assert "Alex Rivera" in request.untrusted_text and request.prefix_blocks == []


def test_forbidden_tex_is_refused_before_any_llm_call(env):
    doc = upload(env, "base.tex", sample_cv().replace("\\begin{document}", "\\write18{id}\n\\begin{document}").encode(), "base_cv_tex")
    llm = FakeLLM({"parse_cv": GOOD})
    with pytest.raises(ParseFailed) as err:
        run(parser(env, llm).parse_document(doc))
    assert err.value.code == "forbidden_content" and llm.requests == []


@pytest.mark.parametrize(("llm_error", "code"), [(LLMError("no_credit"), "no_credit"), (LLMError("invalid_key"), "invalid_key"),
                                                 (ProviderError("bad_output", rejected=True), "provider_rejected")])
def test_provider_errors_surface_as_task_codes(env, llm_error, code):
    doc = upload(env, "cv.pdf", b"%PDF-1.5", "cv_upload")
    with pytest.raises(ParseFailed) as err:
        run(parser(env, FakeLLM({"parse_cv": llm_error})).parse_document(doc))
    assert err.value.code == code


def test_bad_model_output_and_empty_cv(env):
    doc = upload(env, "cv.pdf", b"%PDF-1.5", "cv_upload")
    with pytest.raises(ParseFailed) as err:
        run(parser(env, FakeLLM({"parse_cv": {"facts": "nope"}})).parse_document(doc))
    assert err.value.code == "bad_output"
    with pytest.raises(ParseFailed) as err:
        run(parser(env, FakeLLM({"parse_cv": GOOD}), FakeRender("tiny")).parse_document(doc))
    assert err.value.code == "empty_cv"
    with pytest.raises(ParseFailed) as err:
        run(parser(env, FakeLLM({"parse_cv": GOOD})).parse_document(999))
    assert err.value.code == "not_found"


def test_long_cv_is_chunked_and_capped(env):
    text = ("line of cv text with words\n" * 2000)
    chunks = chunk_text(text)
    assert all(len(c) <= 11000 for c in chunks) and "".join(chunks) == text
    assert [len(c) for c in chunk_text("x" * 25000)] == [11000, 11000, 3000]
    doc = upload(env, "cv.pdf", b"%PDF-1.5", "cv_upload")
    with pytest.raises(ParseFailed) as err:
        run(parser(env, FakeLLM({"parse_cv": GOOD}), FakeRender("w " * 60000)).parse_document(doc))
    assert err.value.code == "too_long"


def test_a_long_cv_stops_before_the_worker_would_cancel_the_task(env, monkeypatch):
    from jhp.cv import parse
    from jhp.llm.pacing import call_time_limit
    from jhp.worker.loop import TASK_TIMEOUT_S

    now, limits = [0.0], []
    monkeypatch.setattr(parse.time, "monotonic", lambda: now[0])

    class Slow(FakeLLM):
        async def complete(self, req):
            limits.append(call_time_limit.get())
            now[0] += 130
            return await super().complete(req)

    doc = upload(env, "cv.pdf", b"%PDF-1.5", "cv_upload")
    with pytest.raises(ParseFailed) as err:
        run(parser(env, Slow({"parse_cv": GOOD}), FakeRender("Kafka line of a long CV\n" * 2000)).parse_document(doc))
    assert err.value.code == "timeout" and limits == [270, 140] and parse.PARSE_TOTAL_S < TASK_TIMEOUT_S
