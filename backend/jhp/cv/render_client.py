"""Worker-side client of the render spool protocol (contract A7). Implements ports.RenderClient.

Writes $SPOOL/in/<uuid>.tmp/{request.json, inputs...}, renames it to in/<uuid> (atomic), waits for
out/<uuid>/result.json, reads the outputs and deletes out/<uuid>. File names are validated with the contract's
SpoolFileName rules before anything touches disk: a name can never start with '-' (option injection), contain a
slash or '..', or collide with request.json/result.json. The client never reads a path outside out/<uuid>/.
"""
from __future__ import annotations

import os
import shutil
import stat
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from contracts.models import RenderLimits, RenderRequest, RenderResult
from contracts.ports import RenderOutcome
from pydantic import ValidationError

from jhp.cv.latex_policy import is_safe_spool_name

WAIT_SECONDS = 90
POLL_SECONDS = 0.25
MAX_OUTPUT_BYTES = 25 * 1024 * 1024


class RenderUnavailable(RuntimeError):
    """The spool is unusable or the sidecar never answered (callers fall back to the base CV)."""


def _is_plain(path: Path) -> bool:
    """A regular file that is not a symlink (lstat: never follow what the spool points at)."""
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def _is_plain_dir(path: Path) -> bool:
    try:
        return stat.S_ISDIR(path.lstat().st_mode)
    except OSError:
        return False


def _discard(path: Path) -> None:
    if path.is_symlink():
        path.unlink(missing_ok=True)
    else:
        shutil.rmtree(path, ignore_errors=True)


class SpoolRenderClient:
    def __init__(self, spool_dir: str | os.PathLike[str], wait_s: float = WAIT_SECONDS, poll_s: float = POLL_SECONDS,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> None:
        self._spool = Path(spool_dir)
        self._wait_s, self._poll_s, self._sleep, self._clock = wait_s, poll_s, sleep, clock

    # -- RenderClient protocol -------------------------------------------------------------------

    def compile(self, files: dict[str, bytes], limits: RenderLimits) -> RenderOutcome:
        mains = [n for n in files if n.endswith(".tex")]
        main = "main.tex" if "main.tex" in files else (mains[0] if len(mains) == 1 else None)
        if main is None:
            raise ValueError("compile needs exactly one .tex file or a main.tex")
        return self._run("compile", main, files, limits)

    def extract(self, name: str, data: bytes) -> str:
        outcome = self._run("extract", name, {name: data}, RenderLimits())
        if not outcome.ok:
            raise RenderUnavailable(f"text extraction failed: {outcome.error_code}")
        return outcome.files.get("text.txt", b"").decode("utf-8", "replace")

    # -- protocol --------------------------------------------------------------------------------

    def _run(self, op: str, main: str, files: dict[str, bytes], limits: RenderLimits) -> RenderOutcome:
        self._validate_names(files)
        if sum(len(b) for b in files.values()) > limits.max_input_bytes:
            return RenderOutcome(ok=False, error_code="too_large")
        request_id = uuid.uuid4()
        request = RenderRequest(schema=1, id=request_id, op=op, main=main, inputs=list(files), limits=limits)
        rid = str(request_id)
        staging, queued = self._spool / "in" / f"{rid}.tmp", self._spool / "in" / rid
        try:
            staging.mkdir(parents=True, mode=0o700)
            for name, data in files.items():
                (staging / name).write_bytes(data)
            (staging / "request.json").write_text(request.model_dump_json(by_alias=True), encoding="utf-8")
            os.rename(staging, queued)
        except OSError as exc:
            shutil.rmtree(staging, ignore_errors=True)
            raise RenderUnavailable("the render spool is not writable") from exc
        return self._await(rid, queued, self._wait_s + limits.timeout_s * self._ahead(rid))

    @staticmethod
    def _validate_names(files: dict[str, bytes]) -> None:
        if not files or len(files) > 32:
            raise ValueError("1 to 32 files are required")
        for name in files:
            if not is_safe_spool_name(name):
                raise ValueError("file name is not allowed in the render spool")

    def _ahead(self, rid: str) -> int:
        """Requests queued or running before ours: the watcher handles one at a time."""
        try:
            queued = [p for p in (self._spool / "in").iterdir() if not p.name.endswith(".tmp") and p.name != rid]
            return min(len(queued) + len(list((self._spool / "work").iterdir())), 20)
        except OSError:
            return 0

    def _await(self, rid: str, queued: Path, wait_s: float) -> RenderOutcome:
        out = self._spool / "out" / rid
        deadline = self._clock() + wait_s
        while not _is_plain(out / "result.json") or not _is_plain_dir(out):
            if self._clock() >= deadline:
                shutil.rmtree(queued, ignore_errors=True)
                return RenderOutcome(ok=False, error_code="timeout", log_tail="the render service did not answer in time")
            self._sleep(self._poll_s)
        try:
            return self._read(rid, out)
        finally:
            _discard(out)

    @staticmethod
    def _read(rid: str, out: Path) -> RenderOutcome:
        try:
            raw = (out / "result.json").read_bytes()
            if len(raw) > 64 * 1024:
                raise ValueError("result.json is too large")
            result = RenderResult.model_validate_json(raw)
        except (OSError, ValueError, ValidationError):
            return RenderOutcome(ok=False, error_code="bad_input", log_tail="unreadable result from the render service")
        if str(result.id) != rid:
            return RenderOutcome(ok=False, error_code="bad_input", log_tail="result id mismatch")
        files: dict[str, bytes] = {}
        total = 0
        for name in result.outputs:
            path = out / name
            if path.is_symlink() or not path.is_file():
                return RenderOutcome(ok=False, error_code="bad_input", log_tail="an output file is missing or not a regular file")
            data = path.read_bytes()
            total += len(data)
            if total > MAX_OUTPUT_BYTES:
                return RenderOutcome(ok=False, error_code="too_large", log_tail="outputs are too large")
            files[name] = data
        return RenderOutcome(ok=result.ok, error_code=result.error_code, files=files, pages=result.pages, log_tail=result.log_tail)

