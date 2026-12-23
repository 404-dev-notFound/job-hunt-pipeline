import sys
from datetime import datetime, timezone

import pytest
from contracts.api_models import DocumentCreate
from contracts.models import GuardCheck, GuardReport
from contracts.ports import DocumentsRepo
from contracts.tables import create_test_engine

from jhp.cv.documents import BlobStore, DocumentStore, StorageError

NOW = datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc)


@pytest.fixture
def stores(tmp_path):
    blobs = BlobStore(tmp_path / "data", tmp_path / "ws")
    docs = DocumentStore(create_test_engine(tmp_path / "t.sqlite"), lambda: NOW)
    return blobs, docs, tmp_path


def test_blob_roundtrip_routes_by_prefix(stores):
    blobs, _, root = stores
    sha, size = blobs.write("blobs/cv/base.tex", b"hello")
    assert size == 5 and len(sha) == 64 and (root / "data" / "blobs" / "cv" / "base.tex").read_bytes() == b"hello"
    blobs.write("applications/J-0001-x-y/cv.tex", b"tex")
    assert (root / "ws" / "applications" / "J-0001-x-y" / "cv.tex").read_bytes() == b"tex"
    assert blobs.read("blobs/cv/base.tex") == b"hello"
    blobs.write("blobs/cv/base.tex", b"v2")
    assert blobs.read("blobs/cv/base.tex") == b"v2"
    assert not list((root / "data" / "blobs" / "cv").glob(".*tmp"))


@pytest.mark.parametrize("rel", ["blobs/../../etc/passwd", "../x", "applications/../../x"])
def test_traversal_refused(stores, rel):
    with pytest.raises(StorageError):
        stores[0].write(rel, b"x")


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_symlink_refused(stores):
    blobs, _, root = stores
    (root / "ws").mkdir()
    (root / "outside").mkdir()
    (root / "ws" / "applications").symlink_to(root / "outside")
    with pytest.raises(StorageError):
        blobs.write("applications/J-1/cv.tex", b"x")


def test_missing_and_oversized(stores):
    with pytest.raises(StorageError):
        stores[0].read("blobs/nope.tex")
    with pytest.raises(StorageError):
        stores[0].write("blobs/big.bin", b"0" * (26 * 1024 * 1024))


def test_document_repo_roundtrip(stores):
    _, docs, _ = stores
    assert isinstance(docs, DocumentsRepo)
    report = GuardReport(ok=True, checks=[GuardCheck(code="x", severity="info", message="m")])
    doc_id = docs.add(DocumentCreate(job_id="J-0042", kind="tailored_tex", path="applications/J-0042-a-b/cv.tex", sha256="a" * 64,
                                     size=3, mime="application/x-tex", guard_report=report))
    row = docs.get(doc_id)
    assert row.file_name == "cv.tex" and row.guard_report == report and row.created_at == NOW
    assert docs.latest("tailored_tex", "J-0042").id == doc_id
    assert docs.latest("tailored_tex") is None and docs.get(999) is None
