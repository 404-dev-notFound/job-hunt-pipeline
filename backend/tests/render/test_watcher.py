import ast
import importlib.util
import io
import json
import shutil
import sys
import uuid
import zipfile
from pathlib import Path

import pytest
from contracts.models import RenderResult

REPO = Path(__file__).resolve().parents[3]
RENDER_DIR = REPO / "render"
HAS_LATEX = shutil.which("latexmk") is not None and (shutil.which("pdflatex") is not None)
HAS_PDFTOTEXT = shutil.which("pdftotext") is not None

MINIMAL = "\\documentclass{article}\n\\begin{document}\nHello spool.\n\\end{document}\n"


@pytest.fixture(scope="module")
def watcher():
    sys.path.insert(0, str(RENDER_DIR))
    try:
        spec = importlib.util.spec_from_file_location("render_watcher_under_test", RENDER_DIR / "watcher.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(RENDER_DIR))
    return module


@pytest.fixture
def spool(watcher, tmp_path):
    watcher.prepare_spool(tmp_path)
    return tmp_path


def submit(spool: Path, files: dict[str, bytes], *, op="compile", main="main.tex", limits=None, request=None, rid=None):
    rid = rid or str(uuid.uuid4())
    tmp = spool / "in" / f"{rid}.tmp"
    tmp.mkdir()
    for name, data in files.items():
        (tmp / name).write_bytes(data)
    body = request if request is not None else {"schema": 1, "id": rid, "op": op, "main": main, "inputs": list(files)}
    if limits is not None and request is None:
        body["limits"] = limits
    (tmp / "request.json").write_text(json.dumps(body), encoding="utf-8")
    tmp.rename(spool / "in" / rid)
    return rid


def result(watcher, spool: Path, rid: str) -> dict:
    watcher.process_pending(spool)
    out = spool / "out" / rid
    data = json.loads((out / "result.json").read_text(encoding="utf-8"))
    RenderResult.model_validate(data)  # every result conforms to the contract model
    assert sys.platform == "win32" or not (spool / "work" / rid).exists()  # Windows may hold a killed child's files briefly
    return data


def test_extract_tex_text_roundtrip(watcher, spool):
    rid = submit(spool, {"cv.tex": b"Alex Rivera \\textbf{Data}"}, op="extract", main="cv.tex")
    data = result(watcher, spool, rid)
    assert data["ok"] and data["outputs"] == ["text.txt"]
    assert (spool / "out" / rid / "text.txt").read_text(encoding="utf-8").startswith("Alex Rivera")


BAD_REQUESTS = [
    ({"schema": 2}, "schema"),
    ({"op": "run"}, "op"),
    ({"main": "-shell-escape"}, "option injection"),
    ({"main": "../main.tex", "inputs": ["../main.tex"]}, "path traversal"),
    ({"inputs": ["main.tex", "sub/x.tex"]}, "subdir"),
    ({"inputs": ["main.tex", "result.json"]}, "reserved"),
    ({"inputs": ["main.tex", "main.tex"]}, "duplicate"),
    ({"inputs": ["other.tex"]}, "main not in inputs"),
    ({"limits": {"timeout_s": 9999}}, "limit range"),
    ({"limits": {"max_input_bytes": 10**9}}, "limit range"),
    ({"extra": 1}, "unknown field"),
    ({"id": "00000000-0000-0000-0000-000000000000"}, "id mismatch"),
    ({"main": "Main.TEX", "inputs": ["Main.TEX"]}, "uppercase"),
]


@pytest.mark.parametrize(("patch", "label"), BAD_REQUESTS, ids=[b[1] for b in BAD_REQUESTS])
def test_bad_requests_fail_closed(watcher, spool, patch, label):
    rid = str(uuid.uuid4())
    request = {"schema": 1, "id": rid, "op": "compile", "main": "main.tex", "inputs": ["main.tex"], **patch}
    safe_files = {"main.tex": MINIMAL.encode()}
    rid = submit(spool, safe_files, request=request, rid=rid)
    data = result(watcher, spool, rid)
    assert not data["ok"] and data["error_code"] == "bad_input"


def test_oversized_upload_rejected(watcher, spool):
    rid = submit(spool, {"cv.pdf": b"%PDF-" + b"0" * (6 * 1024 * 1024)}, op="extract", main="cv.pdf", limits={"max_input_bytes": 5 * 1024 * 1024})
    assert result(watcher, spool, rid)["error_code"] == "too_large"


def test_unexpected_and_hostile_files_rejected(watcher, spool):
    rid = submit(spool, {"main.tex": MINIMAL.encode()}, request={"schema": 1, "id": "x", "op": "compile", "main": "main.tex", "inputs": ["main.tex"]})
    # request id of the file did not match its directory: bad_input
    assert result(watcher, spool, rid)["error_code"] == "bad_input"
    rid = submit(spool, {"main.tex": MINIMAL.encode(), "extra.tex": b"x"}, request={"schema": 1, "id": str(uuid.uuid4()), "op": "compile",
                                                                                       "main": "main.tex", "inputs": ["main.tex"]})
    assert result(watcher, spool, rid)["error_code"] == "bad_input"


def test_latexmkrc_and_odd_extensions_rejected(watcher, spool):
    for name in ("latexmkrc", "notes.sh", "x.pl"):
        rid = submit(spool, {"main.tex": MINIMAL.encode(), name: b"system('id');"})
        assert result(watcher, spool, rid)["error_code"] == "bad_input", name


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_symlink_inputs_rejected(watcher, spool, tmp_path_factory):
    secret = tmp_path_factory.mktemp("secret") / "master.key"
    secret.write_bytes(b"k" * 32)
    rid = str(uuid.uuid4())
    tmp = spool / "in" / f"{rid}.tmp"
    tmp.mkdir()
    (tmp / "main.tex").symlink_to(secret)
    (tmp / "request.json").write_text(json.dumps({"schema": 1, "id": rid, "op": "extract", "main": "main.tex", "inputs": ["main.tex"]}))
    tmp.rename(spool / "in" / rid)
    data = result(watcher, spool, rid)
    assert data["error_code"] == "bad_input"
    assert not (spool / "out" / rid / "text.txt").exists()


def test_stray_entries_are_dropped_not_processed(watcher, spool):
    (spool / "in" / "not-a-uuid").mkdir()
    (spool / "in" / "file.txt").write_text("x")
    (spool / "in" / f"{uuid.uuid4()}.tmp").mkdir()
    assert watcher.process_pending(spool) == 0
    assert sorted(p.name for p in (spool / "in").iterdir() if not p.name.endswith(".tmp")) == []


@pytest.mark.parametrize("snippet", [r"\write18{id}", r"\input{/etc/passwd}", r"\openin1=../../master.key", r"\catcode`\%=12"])
def test_dangerous_tex_never_reaches_latex(watcher, spool, snippet):
    rid = submit(spool, {"main.tex": MINIMAL.replace("Hello", snippet + " Hello").encode()})
    data = result(watcher, spool, rid)
    assert not data["ok"] and data["error_code"] == "bad_input"


def test_forbidden_package_code(watcher, spool):
    rid = submit(spool, {"main.tex": MINIMAL.replace("\\begin{document}", "\\usepackage{shellesc}\n\\begin{document}").encode()})
    assert result(watcher, spool, rid)["error_code"] == "forbidden_package"


def _docx(document_xml: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", document_xml)
    return buf.getvalue()


W = b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>%s</w:body></w:document>'


def test_docx_text_extraction(watcher, spool):
    xml = W % b"<w:p><w:r><w:t>Alex Rivera</w:t></w:r></w:p><w:p><w:r><w:t>Data Engineer</w:t></w:r></w:p>"
    rid = submit(spool, {"cv.docx": _docx(xml)}, op="extract", main="cv.docx")
    data = result(watcher, spool, rid)
    assert data["ok"]
    assert (spool / "out" / rid / "text.txt").read_text(encoding="utf-8") == "Alex Rivera\nData Engineer"


def test_zip_bomb_docx_rejected(watcher, spool):
    bomb = _docx(W % (b"<w:p><w:r><w:t>" + b"A" * (25 * 1024 * 1024) + b"</w:t></w:r></w:p>"))
    assert len(bomb) < 1024 * 1024
    rid = submit(spool, {"cv.docx": bomb}, op="extract", main="cv.docx")
    assert result(watcher, spool, rid)["error_code"] == "too_large"


def test_docx_entities_rejected(watcher, spool):
    xml = b'<!DOCTYPE d [<!ENTITY a "boom">]>' + (W % b"<w:p><w:r><w:t>&a;</w:t></w:r></w:p>")
    rid = submit(spool, {"cv.docx": _docx(xml)}, op="extract", main="cv.docx")
    assert result(watcher, spool, rid)["error_code"] == "bad_input"


def test_not_a_pdf_rejected(watcher, spool):
    rid = submit(spool, {"cv.pdf": b"MZ not a pdf"}, op="extract", main="cv.pdf")
    assert result(watcher, spool, rid)["error_code"] == "bad_input"


def test_garbage_collection_removes_stale_entries(watcher, spool):
    stale = spool / "out" / str(uuid.uuid4())
    stale.mkdir()
    watcher.collect_garbage(spool, now=stale.stat().st_mtime + 10_000)
    assert not stale.exists()


def test_log_tail_strips_paths(watcher):
    assert "/var/spool" not in watcher._strip_paths("error in /var/spool/jhp/work/abc/main.tex line 3 C:\\Users\\x\\main.tex")


def test_watcher_has_no_network_or_shell_imports():
    tree = ast.parse((RENDER_DIR / "watcher.py").read_text(encoding="utf-8"))
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not imported & {"socket", "urllib", "http", "requests", "httpx", "ssl", "ftplib", "smtplib"}
    source = (RENDER_DIR / "watcher.py").read_text(encoding="utf-8")
    assert "shell=True" not in source and "os.system" not in source


@pytest.mark.slow
@pytest.mark.skipif(not HAS_LATEX, reason="latexmk/pdflatex not installed")
def test_compile_produces_pdf_and_counts_pages(watcher, spool):
    rid = submit(spool, {"main.tex": MINIMAL.encode()})
    data = result(watcher, spool, rid)
    assert data["ok"], data
    assert data["outputs"] == ["cv.pdf", "text.txt"] and data["pages"] == 1
    assert "Hello spool." in (spool / "out" / rid / "text.txt").read_text(encoding="utf-8")
    assert (spool / "out" / rid / "cv.pdf").read_bytes()[:5] == b"%PDF-"


@pytest.mark.slow
@pytest.mark.skipif(not HAS_LATEX, reason="latexmk/pdflatex not installed")
def test_page_cap(watcher, spool):
    two = MINIMAL.replace("Hello spool.", "Page one.\\newpage Page two.")
    rid = submit(spool, {"main.tex": two.encode()}, limits={"max_pages": 1})
    assert result(watcher, spool, rid)["error_code"] == "too_many_pages"


@pytest.mark.slow
@pytest.mark.skipif(not HAS_LATEX, reason="latexmk/pdflatex not installed")
def test_latex_error_and_timeout(watcher, spool):
    rid = submit(spool, {"main.tex": MINIMAL.replace("Hello", "\\undefinedmacro Hello").encode()})
    data = result(watcher, spool, rid)
    assert data["error_code"] == "latex_error" and len(data["log_tail"]) <= 4000
    loop = MINIMAL.replace("Hello spool.", "\\def\\a{\\a}\\a")
    rid = submit(spool, {"main.tex": loop.encode()}, limits={"timeout_s": 3})
    assert result(watcher, spool, rid)["error_code"] in {"timeout", "latex_error"}


@pytest.mark.slow
@pytest.mark.skipif(not (HAS_LATEX and HAS_PDFTOTEXT), reason="TeX and poppler not installed")
def test_extract_pdf_text(watcher, spool):
    rid = submit(spool, {"main.tex": MINIMAL.encode()})
    pdf = (spool / "out" / rid / "cv.pdf")
    result(watcher, spool, rid)
    rid2 = submit(spool, {"cv.pdf": pdf.read_bytes()}, op="extract", main="cv.pdf")
    data = result(watcher, spool, rid2)
    assert data["ok"] and "Hello spool." in (spool / "out" / rid2 / "text.txt").read_text(encoding="utf-8")
    assert data["pages"] == 1


def test_policy_copy_in_render_matches_backend():
    backend = (REPO / "backend" / "jhp" / "cv" / "latex_policy.py").read_text(encoding="utf-8")
    assert (RENDER_DIR / "texpolicy.py").read_text(encoding="utf-8") == backend


@pytest.mark.slow
@pytest.mark.skipif(not HAS_LATEX, reason="latexmk/pdflatex not installed")
def test_active_content_in_the_output_pdf_is_refused(watcher, spool, monkeypatch):
    pdfcheck = watcher._module("pdfcheck")
    monkeypatch.setattr(pdfcheck, "scan_pdf", lambda *args: ["active content: /JavaScript"])
    rid = submit(spool, {"main.tex": MINIMAL.encode()})
    data = result(watcher, spool, rid)
    assert not data["ok"] and data["error_code"] == "latex_error" and "active content" in data["log_tail"]
    assert not (spool / "out" / rid / "cv.pdf").exists()


@pytest.mark.slow
@pytest.mark.skipif(not HAS_LATEX, reason="latexmk/pdflatex not installed")
def test_hyperref_cv_passes_the_pdf_screen(watcher, spool):
    from tests.cv.sample_tex import sample_cv

    rid = submit(spool, {"main.tex": sample_cv().encode()})
    data = result(watcher, spool, rid)
    assert data["ok"], data


# Review item 9: spool robustness.
def test_precreated_out_entries_fail_only_their_request(watcher, spool):
    rid = str(uuid.uuid4())
    (spool / "out" / f"{rid}.tmp").write_text("squatter")  # a file where the staging directory goes
    (spool / "out" / rid).mkdir()
    (spool / "out" / rid / "junk").write_text("x")
    first = submit(spool, {"cv.tex": b"first request"}, op="extract", main="cv.tex", rid=rid)
    second = submit(spool, {"cv.tex": b"second request"}, op="extract", main="cv.tex")
    assert watcher.process_pending(spool) == 2  # the queue kept going
    assert json.loads((spool / "out" / first / "result.json").read_text())["ok"]
    assert not (spool / "out" / first / "junk").exists()
    assert json.loads((spool / "out" / second / "result.json").read_text())["ok"]


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_precreated_out_symlinks_are_replaced_not_followed(watcher, spool, tmp_path_factory):
    victim = tmp_path_factory.mktemp("victim")
    rid = str(uuid.uuid4())
    (spool / "out" / f"{rid}.tmp").symlink_to(victim, target_is_directory=True)
    (spool / "out" / rid).symlink_to(victim, target_is_directory=True)
    submit(spool, {"cv.tex": b"hello world"}, op="extract", main="cv.tex", rid=rid)
    assert result(watcher, spool, rid)["ok"]
    assert list(victim.iterdir()) == []


def test_a_crashing_request_does_not_stop_the_queue(watcher, spool, monkeypatch):
    first = submit(spool, {"cv.tex": b"one"}, op="extract", main="cv.tex")
    second = submit(spool, {"cv.tex": b"two"}, op="extract", main="cv.tex")
    real = watcher.process_one

    def flaky(sp, request_id):
        if request_id == first:
            raise OSError("disk full")
        return real(sp, request_id)

    monkeypatch.setattr(watcher, "process_one", flaky)
    assert watcher.process_pending(spool) == 2
    assert (spool / "out" / second / "result.json").exists()
    assert not (spool / "work" / first).exists()


def test_latex_runs_in_scratch_not_in_the_spool_volume(watcher, spool, monkeypatch):
    seen = {}

    def spy(cmd, cwd, env, timeout):
        seen.update(cmd=cmd, cwd=Path(cwd), env=env)
        raise watcher.Reject("latex_error", "spy")

    monkeypatch.setattr(watcher, "run_limited", spy)
    monkeypatch.setattr(watcher.shutil, "which", lambda name: f"/usr/bin/{name}")  # no TeX needed to check the invocation
    rid = submit(spool, {"main.tex": MINIMAL.encode()})
    assert result(watcher, spool, rid)["error_code"] == "latex_error"
    assert spool not in seen["cwd"].parents and seen["cwd"].name == "build"
    # review M12/M13: the flags that make the engine safe are pinned
    assert seen["cmd"][1:] == ["-norc", "-pdf", "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", "-file-line-error", "-silent", "main.tex"]
    assert seen["env"]["openin_any"] == "p" and seen["env"]["openout_any"] == "p" and seen["env"]["shell_escape"] == "f"
    assert "TEXINPUTS" not in seen["env"] and "latexmkrc" not in " ".join(seen["cmd"])


def test_leading_dash_names_are_refused_everywhere(watcher, spool):
    rid = str(uuid.uuid4())
    request = {"schema": 1, "id": rid, "op": "compile", "main": "-shell-escape.tex", "inputs": ["-shell-escape.tex"]}
    submit(spool, {"-shell-escape.tex": MINIMAL.encode()}, request=request, rid=rid)
    assert result(watcher, spool, rid)["error_code"] == "bad_input"
    for raw in ("-x", "-", "--version"):
        with pytest.raises(watcher.Reject):
            watcher.parse_request(json.dumps({"schema": 1, "id": rid, "op": "extract", "main": raw, "inputs": [raw]}).encode(), rid)


def test_foreign_sentinels_come_from_other_requests_only(watcher, spool):
    own, other = str(uuid.uuid4()), str(uuid.uuid4())
    for rid, body in ((own, b"OWN FILE CONTENT that must never be a sentinel ........."), (other, b"OTHER REQUEST CONTENT that must be protected .......")):
        folder = spool / "work" / rid
        folder.mkdir()
        (folder / "main.tex").write_bytes(body)
        (folder / "request.json").write_text("{}")
    (spool / "out" / other).mkdir()
    (spool / "out" / other / "cv.pdf").write_bytes(b"%PDF-1.5\n%binary header shared by every pdf ....................")
    (spool / "out" / other / "result.json").write_text('{"schema": 1, "id": "%s", "ok": true, "error_code": null}' % other)
    sentinels = watcher.foreign_sentinels(spool, own)
    assert b"OTHER REQUEST CONTENT that must be protected ......." in sentinels
    assert not any(s.startswith(b"OWN FILE") or s.startswith(b"%PDF") for s in sentinels) and b"root:x:0:0" in sentinels
    assert any(s.startswith(b'{"schema": 1, "id": "' + other.encode()[:10]) for s in sentinels)
