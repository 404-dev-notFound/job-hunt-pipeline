import asyncio
from types import SimpleNamespace

import pytest
from contracts.api_models import DocumentCreate
from contracts.models import TaskKind
from contracts.tables import create_test_engine

from jhp.cv.documents import BlobStore, DocumentStore
from jhp.cv.facts import FactStore
from jhp.cv.parse import CvParser, ParseFailed
from jhp.worker.handlers import cv as handler
from tests.cv.fakes import FakeLLM, FakeRender
from tests.cv.pairs import pairs

TEXT = "Alex Rivera\nData Engineer, Northwind Freight Ltd, Jan 2022 - present\nAirflow, Kafka, PostgreSQL experience.\n"


@pytest.fixture
def parser(tmp_path):
    engine = create_test_engine(tmp_path / "t.sqlite")
    from datetime import datetime, timezone
    docs = DocumentStore(engine, lambda: datetime(2026, 12, 9, tzinfo=timezone.utc))
    blobs = BlobStore(tmp_path / "d", tmp_path / "w")
    sha, size = blobs.write("blobs/cv/x.pdf", b"%PDF-1")
    doc = docs.add(DocumentCreate(job_id=None, kind="cv_upload", path="blobs/cv/x.pdf", sha256=sha, size=size, mime="application/pdf"))
    llm = FakeLLM({"parse_cv": {"facts": [{"kind": "skill", "data": pairs({"name": "Kafka"}), "source_quote": "Kafka"}]}})
    return CvParser(llm=llm, render=FakeRender(TEXT), facts=FactStore(engine), docs=docs, blobs=blobs), doc


def test_handler_is_registered_for_parse_cv():
    assert handler.HANDLERS == {TaskKind.PARSE_CV: handler.handle_parse_cv}


def test_handler_parses_via_services_attribute(parser):
    p, doc = parser
    ctx = SimpleNamespace(services=SimpleNamespace(cv_parser=p))
    assert asyncio.run(handler.handle_parse_cv(ctx, {"document_id": doc})) == {"facts_added": 1}
    assert p.facts.list()[0].data == {"name": "Kafka"}


def test_handler_uses_configured_factory_and_fails_closed(parser):
    p, doc = parser
    handler.configure(lambda ctx: p)
    try:
        assert asyncio.run(handler.handle_parse_cv(SimpleNamespace(services=None), {"document_id": doc})) == {"facts_added": 1}
    finally:
        handler.configure(None)
    for payload, code in (({"document_id": "1"}, "bad_payload"), ({"document_id": True}, "bad_payload"), ({}, "bad_payload"), ({"document_id": doc}, "not_configured")):
        with pytest.raises(Exception) as err:
            asyncio.run(handler.handle_parse_cv(SimpleNamespace(services=None), payload))
        assert err.value.code == code


def test_parse_failures_keep_their_code(parser):
    p, _ = parser
    with pytest.raises(Exception) as err:
        asyncio.run(handler.handle_parse_cv(SimpleNamespace(services=SimpleNamespace(cv_parser=p)), {"document_id": 999}))
    assert err.value.code == "not_found" and isinstance(err.value, (ParseFailed, Exception))
