"""Render spool watcher (contract A7): compiles LaTeX and extracts text from PDF/DOCX/TeX inside the sandbox.

Runs with network_mode: none, a read-only root and only the jhp_spool volume. Standard library only
(plus the latexmk/pdflatex/pdftotext/pdfinfo binaries of the image). The spool directory is the only thing it
reads or writes: $SPOOL/in/<id>/ (request.json + inputs) -> work/<id>/ -> out/<id>/ (result.json + outputs).

Security rules enforced here, independent of the worker's own checks:
- request.json is validated field by field; names match ^[a-z0-9][a-z0-9_.-]{0,63}$ (no option injection, no
  subdirectories, no reserved names); only regular files, never symlinks; input size caps; no latexmkrc.
- every .tex/.sty/.cls input passes texpolicy (no I/O or token-building primitives, package allow-list).
- latexmk runs with -norc, -no-shell-escape, openin_any=p, openout_any=p, a timeout and file-size limits.
- DOCX is read with zipfile + ElementTree after zip-bomb and DTD/entity checks; nothing is ever executed.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from xml.etree import ElementTree


POLL_SECONDS = 0.5
SPOOL = Path(os.environ.get("JHP_SPOOL_DIR", "/var/spool/jhp"))
HEARTBEAT = Path(os.environ.get("JHP_HEARTBEAT_FILE", "/tmp/render.heartbeat"))
MAX_HEARTBEAT_AGE_S = 30
SPOOL_DIRS = ("in", "work", "out")

NAME = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
RESERVED = frozenset({"request.json", "result.json"})
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
MAX_REQUEST_BYTES = 65536
MAX_INPUT_BYTES = 5 * 1024 * 1024
COMPILE_EXTENSIONS = (".tex", ".sty", ".cls")
BLOCKED_NAMES = frozenset({"latexmkrc", "texmf.cnf"})
MAX_OUTPUT_PDF_BYTES = 20 * 1024 * 1024
MAX_TEXT_BYTES = 2 * 1024 * 1024
MAX_FILE_WRITE = 64 * 1024 * 1024
LOG_TAIL = 4000
STALE_AFTER_S = 600
DOCX_MAX_ENTRIES = 1000
DOCX_MAX_UNCOMPRESSED = 30 * 1024 * 1024
DOCX_MAX_RATIO = 100
ERROR_CODES = ("timeout", "latex_error", "too_many_pages", "bad_input", "too_large", "forbidden_package")


class Reject(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


# --------------------------------------------------------------------------- spool layout and liveness

def prepare_spool(spool: Path = SPOOL) -> list[Path]:
    made = []
    for name in SPOOL_DIRS:
        path = spool / name
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        made.append(path)
    return made


def heartbeat_is_fresh(heartbeat: Path = HEARTBEAT, max_age_s: float = MAX_HEARTBEAT_AGE_S) -> bool:
    try:
        return time.time() - int(heartbeat.read_text(encoding="ascii")) <= max_age_s
    except (OSError, ValueError):
        return False


# --------------------------------------------------------------------------- request validation

def _is_int(value: object, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def parse_request(raw: bytes, dir_id: str) -> dict:
    if len(raw) > MAX_REQUEST_BYTES:
        raise Reject("bad_input", "request.json is too large")
    try:
        req = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise Reject("bad_input", "request.json is not valid JSON") from exc
    required = {"schema", "id", "op", "main", "inputs"}
    if not isinstance(req, dict) or not required <= set(req) <= required | {"limits"}:
        raise Reject("bad_input", "request.json has missing or unknown fields")
    if req["schema"] != 1 or isinstance(req["schema"], bool):
        raise Reject("bad_input", "unsupported schema")
    if not isinstance(req["id"], str) or req["id"] != dir_id or not UUID_RE.match(dir_id):
        raise Reject("bad_input", "id does not match the spool directory")
    if req["op"] not in ("compile", "extract"):
        raise Reject("bad_input", "unknown op")
    names = req["inputs"]
    if not isinstance(names, list) or not 1 <= len(names) <= 32 or len(set(map(str, names))) != len(names):
        raise Reject("bad_input", "inputs must be 1-32 unique names")
    for name in [req["main"], *names]:
        if not isinstance(name, str) or not NAME.match(name) or name in RESERVED:
            raise Reject("bad_input", "invalid file name")
    if req["main"] not in names:
        raise Reject("bad_input", "main must be one of inputs")
    if req["op"] == "compile" and not req["main"].endswith(".tex"):
        raise Reject("bad_input", "compile needs a .tex main file")
    limits = req.get("limits", {})
    if not isinstance(limits, dict) or set(limits) - {"timeout_s", "max_pages", "max_input_bytes"}:
        raise Reject("bad_input", "invalid limits")
    merged = {"timeout_s": limits.get("timeout_s", 60), "max_pages": limits.get("max_pages", 2),
              "max_input_bytes": limits.get("max_input_bytes", MAX_INPUT_BYTES)}
    if not (_is_int(merged["timeout_s"], 1, 120) and _is_int(merged["max_pages"], 1, 10)
            and _is_int(merged["max_input_bytes"], 1, MAX_INPUT_BYTES)):
        raise Reject("bad_input", "limits out of range")
    req["limits"] = merged
    return req


def check_inputs(work: Path, req: dict) -> None:
    """Only the named inputs (+ request.json) may exist, as regular files within the size cap."""
    expected = set(req["inputs"]) | {"request.json"}
    total = 0
    present = set()
    for entry in os.scandir(work):
        if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
            raise Reject("bad_input", "only regular files are accepted")
        present.add(entry.name)
        total += entry.stat(follow_symlinks=False).st_size
    if present != expected:
        raise Reject("bad_input", "the spool directory does not match the request")
    if total > req["limits"]["max_input_bytes"]:
        raise Reject("too_large", "inputs exceed the size limit")
    if req["op"] == "compile":
        for name in req["inputs"]:
            if name in BLOCKED_NAMES or not name.endswith(COMPILE_EXTENSIONS):
                raise Reject("bad_input", "this file type cannot be compiled")


# --------------------------------------------------------------------------- running tools

def _strip_paths(text: str) -> str:
    text = re.sub(r"[A-Za-z]:\\[^\s\"')]+", "<path>", text)
    return re.sub(r"(?<![\w<])/(?:[\w.+-]+/)+[\w.+-]*", "<path>", text)


def _limit_child() -> None:
    import resource  # POSIX only; runs in the child between fork and exec
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_FILE_WRITE, MAX_FILE_WRITE))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def sandbox_env(scratch: Path) -> dict[str, str]:
    keep = ("PATH", "SYSTEMROOT", "SYSTEMDRIVE", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA", "USERPROFILE", "LANG")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env.update({"openin_any": "p", "openout_any": "p", "shell_escape": "f", "HOME": str(scratch),
                "TEXMFVAR": str(scratch / "var"), "TEXMFCONFIG": str(scratch / "cfg"), "SOURCE_DATE_EPOCH": "0",
                "FORCE_SOURCE_DATE": "1"})
    return env


def _kill(proc: subprocess.Popen) -> None:
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except OSError:
        pass
    proc.wait()


def run_limited(cmd: list[str], cwd: Path, env: dict[str, str], timeout: int) -> tuple[int, bytes]:
    """Run without a shell; bounded output; the whole process group is killed on timeout (Reject('timeout'))."""
    posix = os.name == "posix"
    with tempfile.TemporaryFile() as sink:
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT,
                                start_new_session=posix, preexec_fn=_limit_child if posix else None)
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            _kill(proc)
            raise Reject("timeout", "compilation timed out") from exc
        sink.seek(0)
        return code, sink.read(MAX_TEXT_BYTES)


def count_pages(pdf: Path, env: dict[str, str], timeout: int) -> int:
    pdfinfo = shutil.which("pdfinfo")
    if pdfinfo:
        try:
            code, out = run_limited([pdfinfo, pdf.name], pdf.parent, env, min(timeout, 20))
            match = re.search(rb"^Pages:\s+(\d+)\s*$", out, re.M)
            if code == 0 and match:
                return int(match.group(1))
        except Reject:
            pass
    return len(re.findall(rb"/Type\s*/Page(?![A-Za-z])", pdf.read_bytes()))


def _make_scratch_dirs(scratch: Path) -> None:
    for sub in ("var", "cfg"):
        (scratch / sub).mkdir(parents=True, exist_ok=True)


# --------------------------------------------------------------------------- compile

def _module(name: str):
    """Sibling modules (texpolicy, pdfcheck) are imported lazily so this file also loads from a path not on sys.path."""
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    return __import__(name)


def pdf_text_layer(pdf: Path, env: dict[str, str], timeout: int) -> str:
    """The text layer of a compiled PDF, read here in the sandbox so the worker never parses PDFs."""
    pdftotext = shutil.which("pdftotext")
    if pdftotext is None:
        return ""
    try:
        code, out = run_limited([pdftotext, "-layout", "-enc", "UTF-8", pdf.name, "-"], pdf.parent, env, min(timeout, 30))
    except Reject:
        return ""
    return out.decode("utf-8", "replace") if code == 0 else ""


SENTINEL_BYTES = 64
MAX_SENTINEL_FILES = 200
FIXED_SENTINELS = (b"root:x:0:0", b"/bin/bash", b"BEGIN PRIVATE KEY")


def _is_text(head: bytes) -> bool:
    try:
        decoded = head.decode("utf-8", "ignore")
    except UnicodeError:
        return False
    return all(c in "\n\r\t" or c >= " " for c in decoded) and not head.startswith(b"%PDF-")


def foreign_sentinels(spool: Path, own_id: str) -> list[bytes]:
    """Opening bytes of every file that belongs to ANOTHER request (and a few system-file markers).

    TeX runs as the same uid as the spool owner and the container has no capability to drop to another one, so a
    template that slips past the policy could read other requests' files. A compiled PDF that contains the bytes of
    such a file is refused (pdfcheck decodes every stream before looking)."""
    found: list[bytes] = list(FIXED_SENTINELS)
    count = 0
    for sub in SPOOL_DIRS:
        base = spool / sub
        try:
            entries = list(base.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.name.removesuffix(".tmp") == own_id or entry.is_symlink() or not entry.is_dir():
                continue
            for item in entry.iterdir():
                if count >= MAX_SENTINEL_FILES:
                    return found
                try:
                    if item.is_symlink() or not item.is_file() or item.name == "request.json" or item.suffix == ".pdf":
                        continue
                    with open(item, "rb") as handle:
                        head = handle.read(SENTINEL_BYTES)
                except OSError:
                    continue
                count += 1
                if len(head.strip()) >= 16 and _is_text(head):  # binary heads (PDF headers...) are shared by every file of the kind
                    found.append(head)
    return found


def do_compile(work: Path, req: dict, scratch: Path) -> dict:
    texpolicy = _module("texpolicy")
    for name in req["inputs"]:
        violations = texpolicy.scan_tex((work / name).read_bytes())
        if violations:
            code = "forbidden_package" if any(v.code == "forbidden_package" for v in violations) else "bad_input"
            raise Reject(code, "; ".join(f"{v.message} (line {v.line})" for v in violations[:3]))
    _make_scratch_dirs(scratch)
    latexmk = shutil.which("latexmk")
    if latexmk is None:
        raise Reject("latex_error", "latexmk is not installed")
    main = req["main"]
    cmd = [latexmk, "-norc", "-pdf", "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", "-file-line-error",
           "-silent", main]
    env = sandbox_env(scratch)
    timeout = req["limits"]["timeout_s"]
    build = scratch / "build"  # TeX writes here (tmpfs in the container), so \openout cannot fill the spool volume
    build.mkdir(exist_ok=True)
    for name in req["inputs"]:
        shutil.copyfile(work / name, build / name)
    code, out = run_limited(cmd, build, env, timeout)
    pdf = build / (main[:-4] + ".pdf")
    if code != 0 or not pdf.is_file():
        log = build / (main[:-4] + ".log")
        tail = log.read_bytes()[-LOG_TAIL * 2:] if log.is_file() else out[-LOG_TAIL * 2:]
        raise Reject("latex_error", tail.decode("utf-8", "replace"))
    if pdf.stat().st_size > MAX_OUTPUT_PDF_BYTES:
        raise Reject("too_large", "the PDF is too large")
    pages = count_pages(pdf, env, timeout)
    if pages > req["limits"]["max_pages"]:
        raise Reject("too_many_pages", f"Output has {pages} pages")
    data = pdf.read_bytes()
    problems = _module("pdfcheck").scan_pdf(data, foreign_sentinels(work.parent.parent, work.name))
    if problems:
        raise Reject("latex_error", "the PDF was refused: " + "; ".join(problems[:3]))
    text = pdf_text_layer(pdf, env, timeout).encode("utf-8")[:MAX_TEXT_BYTES]
    return {"outputs": {"cv.pdf": data, "text.txt": text}, "pages": pages, "log_tail": f"Output written ({pages} pages)."}


# --------------------------------------------------------------------------- extract

def docx_text(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > DOCX_MAX_ENTRIES or sum(i.file_size for i in infos) > DOCX_MAX_UNCOMPRESSED:
                raise Reject("too_large", "the document is too large when unpacked")
            info = next((i for i in infos if i.filename == "word/document.xml"), None)
            if info is None:
                raise Reject("bad_input", "not a Word document")
            if info.compress_size and info.file_size / info.compress_size > DOCX_MAX_RATIO:
                raise Reject("too_large", "the document looks like a zip bomb")
            xml = archive.read(info)
    except zipfile.BadZipFile as exc:
        raise Reject("bad_input", "not a valid zip file") from exc
    if re.search(rb"<!\s*(?:DOCTYPE|ENTITY)", xml, re.I):
        raise Reject("bad_input", "DTDs and entities are not allowed")
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise Reject("bad_input", "the document XML is invalid") from exc
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    paragraphs = []
    for para in root.iter(f"{ns}p"):
        parts = []
        for node in para.iter():
            if node.tag == f"{ns}t" and node.text:
                parts.append(node.text)
            elif node.tag == f"{ns}tab":
                parts.append("\t")
            elif node.tag == f"{ns}br":
                parts.append("\n")
        paragraphs.append("".join(parts))
    return "\n".join(paragraphs)


def do_extract(work: Path, req: dict, scratch: Path) -> dict:
    main = work / req["main"]
    lower = req["main"].lower()
    env = sandbox_env(scratch)
    _make_scratch_dirs(scratch)
    pages = None
    if lower.endswith(".pdf"):
        if main.read_bytes()[:5] != b"%PDF-":
            raise Reject("bad_input", "not a PDF")
        pdftotext = shutil.which("pdftotext")
        if pdftotext is None:
            raise Reject("bad_input", "pdftotext is not installed")
        code, out = run_limited([pdftotext, "-layout", "-enc", "UTF-8", main.name, "-"], work, env, req["limits"]["timeout_s"])
        if code != 0:
            raise Reject("bad_input", "the PDF could not be read")
        text = out.decode("utf-8", "replace")
        pages = count_pages(main, env, req["limits"]["timeout_s"])
    elif lower.endswith(".docx"):
        text = docx_text(main)
    elif lower.endswith((".tex", ".txt", ".md")):
        text = main.read_bytes()[:MAX_TEXT_BYTES].decode("utf-8", "replace")
    else:
        raise Reject("bad_input", "unsupported file type")
    return {"outputs": {"text.txt": text.encode("utf-8")[:MAX_TEXT_BYTES]}, "pages": pages, "log_tail": ""}


# --------------------------------------------------------------------------- spool processing

def write_result(spool: Path, request_id: str, ok: bool, code: str | None, outputs: dict[str, bytes], pages: int | None, log: str) -> None:
    out_dir = spool / "out"
    tmp, final = out_dir / f"{request_id}.tmp", out_dir / request_id
    _remove(tmp)  # a symlink, file or directory pre-created by anyone is removed, never followed
    _remove(final)
    tmp.mkdir(mode=0o700)
    for name, data in outputs.items():
        (tmp / name).write_bytes(data)
    result = {"schema": 1, "id": request_id, "ok": ok, "error_code": code, "outputs": sorted(outputs), "pages": pages,
              "log_tail": _strip_paths(log)[-LOG_TAIL:]}
    (tmp / "result.json").write_text(json.dumps(result), encoding="utf-8")
    os.rename(tmp, final)


def process_one(spool: Path, request_id: str) -> None:
    work = spool / "work" / request_id
    scratch = Path(tempfile.mkdtemp(prefix="render-"))
    try:
        try:
            raw = work / "request.json"
            if raw.is_symlink() or not raw.is_file():
                raise Reject("bad_input", "request.json is missing")
            req = parse_request(raw.read_bytes(), request_id)
            check_inputs(work, req)
            done = do_compile(work, req, scratch) if req["op"] == "compile" else do_extract(work, req, scratch)
            write_result(spool, request_id, True, None, done["outputs"], done["pages"], done["log_tail"])
        except Reject as rej:
            write_result(spool, request_id, False, rej.code, {}, None, rej.detail)
        except Exception:
            write_result(spool, request_id, False, "bad_input", {}, None, "internal error while processing the request")
    finally:
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(scratch, ignore_errors=True)


def _remove(path: Path) -> None:
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink()
    except OSError:
        pass


def claim(spool: Path, name: str) -> str | None:
    """Move in/<id> to work/<id>. Returns the id, or None when the entry is not a claimable request directory."""
    source = spool / "in" / name
    if name.endswith(".tmp"):
        return None
    if not UUID_RE.match(name) or source.is_symlink() or not source.is_dir():
        _remove(source)  # stray files, symlinks and oddly named directories never stay in the queue
        return None
    target = spool / "work" / name
    shutil.rmtree(target, ignore_errors=True)
    try:
        os.rename(source, target)
    except OSError:
        return None
    return name


def collect_garbage(spool: Path, now: float | None = None) -> None:
    """Drop abandoned half-written requests and results nobody collected."""
    now = time.time() if now is None else now
    for sub in SPOOL_DIRS:
        for entry in (spool / sub).iterdir():
            try:
                stale = now - entry.lstat().st_mtime > STALE_AFTER_S
            except OSError:
                continue
            if stale:
                _remove(entry)


def process_pending(spool: Path = SPOOL) -> int:
    handled = 0
    for entry in sorted((spool / "in").iterdir(), key=lambda p: p.name):
        request_id = claim(spool, entry.name)
        if request_id:
            try:
                process_one(spool, request_id)
            except Exception:  # one bad request must never stop the queue (e.g. an unwritable out/<id>)
                shutil.rmtree(spool / "work" / request_id, ignore_errors=True)
            handled += 1
    return handled


class Watcher:
    def __init__(self, spool: Path = SPOOL, heartbeat: Path = HEARTBEAT) -> None:
        self.spool = spool
        self.heartbeat = heartbeat
        self.running = True

    def stop(self, *_: object) -> None:
        self.running = False

    def run(self, max_polls: int | None = None) -> int:
        prepare_spool(self.spool)
        polls = 0
        last_gc = 0.0
        while self.running and (max_polls is None or polls < max_polls):
            self.heartbeat.write_text(str(int(time.time())), encoding="ascii")
            process_pending(self.spool)
            if time.time() - last_gc > 60:
                collect_garbage(self.spool)
                last_gc = time.time()
            polls += 1
            if max_polls is None or polls < max_polls:
                time.sleep(POLL_SECONDS)
        return polls


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["--healthcheck"]:
        return 0 if heartbeat_is_fresh(HEARTBEAT) else 1
    watcher = Watcher()
    signal.signal(signal.SIGTERM, watcher.stop)
    signal.signal(signal.SIGINT, watcher.stop)
    watcher.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
