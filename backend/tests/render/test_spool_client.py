import importlib.util
import json
import sys
from pathlib import Path

import pytest
from contracts.models import RenderLimits
from contracts.ports import RenderClient

from jhp.cv.render_client import RenderUnavailable, SpoolRenderClient

RENDER_DIR = Path(__file__).resolve().parents[3] / "render"


@pytest.fixture(scope="module")
def watcher():
    sys.path.insert(0, str(RENDER_DIR))
    try:
        spec = importlib.util.spec_from_file_location("render_watcher_client_tests", RENDER_DIR / "watcher.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(RENDER_DIR))
    return module


@pytest.fixture
def spool(watcher, tmp_path):
    watcher.prepare_spool(tmp_path)
    return tmp_path


def client(spool, watcher=None, **kw):
    sleep = (lambda _s: watcher.process_pending(spool)) if watcher else (lambda _s: None)
    return SpoolRenderClient(spool, sleep=sleep, **kw)


def test_implements_the_port(spool):
    assert isinstance(client(spool), RenderClient)


def test_extract_end_to_end_through_the_real_watcher(watcher, spool):
    text = client(spool, watcher).extract("cv.tex", b"Alex Rivera \\textbf{Data}")
    assert text.startswith("Alex Rivera")
    assert list((spool / "out").iterdir()) == []  # result directory deleted after reading
    assert list((spool / "in").iterdir()) == []


def test_compile_failure_is_reported_not_raised(watcher, spool):
    outcome = client(spool, watcher).compile({"main.tex": b"\\write18{id}"}, RenderLimits())
    assert not outcome.ok and outcome.error_code == "bad_input"


def test_request_is_written_atomically_with_contract_shape(spool):
    seen = {}

    def sleep(_s):
        queued = next((spool / "in").iterdir())
        assert not queued.name.endswith(".tmp")
        seen["request"] = json.loads((queued / "request.json").read_text(encoding="utf-8"))
        seen["files"] = sorted(p.name for p in queued.iterdir())
        raise StopIteration

    c = SpoolRenderClient(spool, sleep=sleep)
    with pytest.raises(StopIteration):
        c.compile({"main.tex": b"x", "extra.sty": b"y"}, RenderLimits(max_pages=3))
    req = seen["request"]
    assert req["schema"] == 1 and req["op"] == "compile" and req["main"] == "main.tex"
    assert req["limits"]["max_pages"] == 3 and seen["files"] == ["extra.sty", "main.tex", "request.json"]


@pytest.mark.parametrize("name", ["-shell-escape", "../x.tex", "a/b.tex", "Main.tex", "request.json", "result.json", "", ".x", "x" * 70])
def test_unsafe_names_never_reach_the_spool(spool, name):
    with pytest.raises(ValueError):
        client(spool).compile({name: b"x", "main.tex": b"y"}, RenderLimits())
    assert list((spool / "in").iterdir()) == []


def test_oversized_input_is_refused_before_writing(spool):
    out = client(spool).compile({"main.tex": b"x" * 100}, RenderLimits(max_input_bytes=10))
    assert out.error_code == "too_large" and list((spool / "in").iterdir()) == []


def test_timeout_removes_the_unclaimed_request(spool):
    ticks = iter(range(0, 1000, 50))
    c = SpoolRenderClient(spool, wait_s=90, sleep=lambda _s: None, clock=lambda t=ticks: next(t))
    out = c.compile({"main.tex": b"x"}, RenderLimits())
    assert out.error_code == "timeout" and list((spool / "in").iterdir()) == []


def _answer(spool, build):
    def sleep(_s):
        queued = next((spool / "in").iterdir())
        rid = queued.name
        out = spool / "out" / rid
        if out.exists() or out.is_symlink():
            return  # answer once, whatever the client polls
        out.mkdir(parents=True)
        build(rid, out)
    return sleep


def test_hostile_results_are_contained(spool):
    def bad_json(rid, out):
        (out / "result.json").write_text("{not json")

    def wrong_id(rid, out):
        (out / "result.json").write_text(json.dumps({"schema": 1, "id": "9d2a4b7e-1c3f-4e5a-8b6d-0f1e2d3c4b5a", "ok": False,
                                                      "error_code": "latex_error", "outputs": []}))

    def traversal(rid, out):
        (out / "result.json").write_text(json.dumps({"schema": 1, "id": rid, "ok": True, "error_code": None, "outputs": ["../../x.pdf"]}))

    def missing_output(rid, out):
        (out / "result.json").write_text(json.dumps({"schema": 1, "id": rid, "ok": True, "error_code": None, "outputs": ["cv.pdf"]}))

    for build in (bad_json, wrong_id, traversal, missing_output):
        c = SpoolRenderClient(spool, sleep=_answer(spool, build))
        out = c.compile({"main.tex": b"x"}, RenderLimits())
        assert not out.ok and out.error_code == "bad_input", build.__name__
        for leftover in (spool / "in").iterdir():
            import shutil
            shutil.rmtree(leftover)


def test_extract_failure_raises(spool, watcher):
    with pytest.raises(RenderUnavailable):
        client(spool, watcher).extract("cv.pdf", b"not a pdf")


def test_good_result_returns_files_and_pages(spool):
    def good(rid, out):
        (out / "cv.pdf").write_bytes(b"%PDF-1.5 x")
        (out / "result.json").write_text(json.dumps({"schema": 1, "id": rid, "ok": True, "error_code": None, "outputs": ["cv.pdf"], "pages": 2}))

    out = SpoolRenderClient(spool, sleep=_answer(spool, good)).compile({"main.tex": b"x"}, RenderLimits())
    assert out.ok and out.files == {"cv.pdf": b"%PDF-1.5 x"} and out.pages == 2


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_symlinked_result_directory_or_file_is_never_read(spool, tmp_path_factory):
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    (elsewhere / "result.json").write_text(json.dumps({"schema": 1, "id": "x", "ok": True, "error_code": None, "outputs": ["cv.pdf"]}))
    (elsewhere / "cv.pdf").write_bytes(b"%PDF-1 stolen")

    def link_dir(rid, out):
        out.rmdir()
        out.symlink_to(elsewhere, target_is_directory=True)

    def link_file(rid, out):
        (out / "result.json").symlink_to(elsewhere / "result.json")

    for build in (link_dir, link_file):
        ticks = iter(range(0, 10000, 30))
        c = SpoolRenderClient(spool, wait_s=90, sleep=_answer(spool, build), clock=lambda t=ticks: next(t))
        assert c.compile({"main.tex": b"x"}, RenderLimits()).error_code == "timeout", build.__name__
        for leftover in (spool / "in").iterdir():
            import shutil
            shutil.rmtree(leftover)


def test_names_are_checked_before_the_contract_models(spool):
    for name in ("-shell-escape", "../x.tex", "Main.tex", "request.json"):
        with pytest.raises(ValueError, match="not allowed"):
            SpoolRenderClient._validate_names({name: b"x"})


def test_wait_scales_with_the_queue_ahead(spool):
    for i in range(3):
        (spool / "in" / f"00000000-0000-0000-0000-00000000000{i}").mkdir()
    seen = []
    ticks = iter(range(0, 10_000, 40))

    def clock():
        seen.append(next(ticks))
        return seen[-1]

    out = SpoolRenderClient(spool, wait_s=90, sleep=lambda _s: None, clock=clock).compile({"main.tex": b"x"}, RenderLimits(timeout_s=60))
    assert out.error_code == "timeout" and seen[-1] > 90 + 60 * 2  # waited longer than the idle 90 s
