import importlib.util
import sys
import zlib
from pathlib import Path

import pytest

RENDER_DIR = Path(__file__).resolve().parents[3] / "render"


@pytest.fixture(scope="module")
def pdfcheck():
    spec = importlib.util.spec_from_file_location("render_pdfcheck_under_test", RENDER_DIR / "pdfcheck.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def pdf(*objects: bytes, stream: bytes | None = None) -> bytes:
    body = b"".join(f"{i} 0 obj\n".encode() + o + b"\nendobj\n" for i, o in enumerate(objects, start=1))
    if stream is not None:
        body += b"9 0 obj\n<< /Type /ObjStm /N 1 /First 4 /Filter /FlateDecode /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream\nendobj\n"
    return b"%PDF-1.5\n" + body + b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"


ACTIVE = [
    (b"<< /S /JavaScript /JS (app.alert(1)) >>", "/JavaScript"),
    (b"<< /A << /S /Launch /F (/bin/sh) >> >>", "/Launch"),
    (b"<< /Type /Catalog /AA << /O 2 0 R >> >>", "/AA"),
    (b"<< /Type /Catalog /OpenAction << /S /JavaScript /JS (x) >> >>", "/OpenAction"),
    (b"<< /Type /Catalog /OpenAction 5 0 R >>", "/OpenAction"),
    (b"<< /Type /Filespec /EF << /F 2 0 R >> /Type /EmbeddedFile >>", "/EmbeddedFile"),
    (b"<< /S /SubmitForm /F (https://example.org) >>", "/SubmitForm"),
    (b"<< /S /GoToR /F (other.pdf) >>", "/GoToR"),
    (b"<< /S /URI /URI (javascript:alert(1)) >>", "link target"),
    (b"<< /S /URI /URI (file:///etc/passwd) >>", "link target"),
    (b"<< /S /URI /URI <6a6176617363726970743a31> >>", "link target"),
    (b"<< /S /URI /URI (run:/bin/sh) >>", "link target"),
]


@pytest.mark.parametrize(("obj", "needle"), ACTIVE, ids=[a[1] + str(i) for i, a in enumerate(ACTIVE)])
def test_active_content_is_refused(pdfcheck, obj, needle):
    problems = pdfcheck.scan_pdf(pdf(obj))
    assert any(needle in p for p in problems), problems


def test_active_content_inside_compressed_object_stream_is_found(pdfcheck):
    packed = zlib.compress(b"<< /S /JavaScript /JS (app.alert(1)) >>")
    assert any("/JavaScript" in p for p in pdfcheck.scan_pdf(pdf(b"<< /Type /Catalog >>", stream=packed)))


def test_decompression_bomb_is_refused(pdfcheck):
    packed = zlib.compress(b"0" * (60 * 1024 * 1024))
    assert any("too large" in p for p in pdfcheck.scan_pdf(pdf(b"<< /Type /Catalog >>", stream=packed)))


def test_harmless_pdfs_pass(pdfcheck):
    assert pdfcheck.scan_pdf(pdf(
        b"<< /Type /Catalog /OpenAction 2 0 R >>", b"<< /S /GoTo /D [3 0 R /Fit] >>",
        b"<< /S /URI /URI (https://example.com/a) >>", b"<< /S /URI /URI (mailto:a@example.com) >>",
        b"<< /Type /Page /Contents 4 0 R >>")) == []
    page_text = b"<< /Length 20 >>\nstream\nBT (the text /JS and /Launch) Tj ET\nendstream"
    assert pdfcheck.scan_pdf(pdf(b"<< /Type /Catalog /OpenAction [3 0 R /Fit] >>", page_text)) == []


def test_not_a_pdf(pdfcheck):
    assert pdfcheck.scan_pdf(b"MZ...") == ["not a PDF"]


def _objstm(*bodies: bytes) -> bytes:
    """A compressed object stream holding objects 1..n (as pdfTeX writes them), plus its dictionary text for pdf()."""
    offsets, blob = [], b""
    for body in bodies:
        offsets.append(len(blob))
        blob += body + b"\n"
    header = b" ".join(f"{i} {o}".encode() for i, o in enumerate(offsets, start=1)) + b"\n"
    return zlib.compress(header + blob), len(bodies), len(header)


def _pdf_with_objstm(*bodies: bytes) -> bytes:
    packed, n, first = _objstm(*bodies)
    return (b"%%PDF-1.5\n9 0 obj\n<< /Type /ObjStm /N %d /First %d /Filter /FlateDecode /Length %d >>\nstream\n" % (n, first, len(packed))
            + packed + b"\nendstream\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n")


def test_compressed_open_action_to_a_goto_destination_passes(pdfcheck):
    data = _pdf_with_objstm(b"<< /Type /Catalog /OpenAction 2 0 R >>", b"<< /S /GoTo /D [3 0 R /Fit] >>")
    assert pdfcheck.scan_pdf(data) == []


def test_compressed_open_action_to_javascript_is_refused(pdfcheck):
    data = _pdf_with_objstm(b"<< /Type /Catalog /OpenAction 2 0 R >>", b"<< /S /JavaScript /JS (app.alert(1)) >>")
    problems = pdfcheck.scan_pdf(data)
    assert any("/OpenAction" in p for p in problems) and any("/JavaScript" in p for p in problems)


# Re-review blocker 2: bytes of files that are not part of the request must never end up in an output PDF.
def _flate_pdf(payload: bytes) -> bytes:
    packed = zlib.compress(payload)
    return b"%%PDF-1.5\n7 0 obj\n<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(packed) + packed + b"\nendstream\nendobj\n%%EOF\n"


def test_foreign_file_bytes_inside_a_compressed_stream_are_refused(pdfcheck):
    other = b"\\documentclass[11pt]{article}\n\\usepackage{secret-of-another-request}\n"
    problems = pdfcheck.scan_pdf(_flate_pdf(b"x" * 100 + other + b"y"), sentinels=[other[:64]])
    assert any("not part of this request" in p for p in problems)
    assert pdfcheck.scan_pdf(_flate_pdf(b"harmless page content"), sentinels=[other[:64], b"root:x:0:0"]) == []
    assert any("not part of this request" in p for p in pdfcheck.scan_pdf(_flate_pdf(b"root:x:0:0:root:/root:/bin/bash"), sentinels=[b"root:x:0:0"]))
