"""The compose healthcheck runs this module every minute: it must stay cheap, so it may import the stdlib only."""
import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from sqlalchemy import insert

from contracts import tables
from jhp.worker.heartbeat import MAX_HEARTBEAT_AGE_S
from jhp.worker.loop import TASK_TIMEOUT_S
from jhp.worker.main import STUCK_AFTER_S, Worker, build_service, serve

BACKEND = Path(__file__).resolve().parents[2]
HEAVY = ("sqlalchemy", "pydantic", "contracts", "asyncio", "jhp.db", "jhp.pipeline", "jhp.worker.main")


def probe(heartbeat: Path, *code: str, extra_path: tuple[str, ...] = ()) -> subprocess.CompletedProcess:
    env = {**os.environ, "JHP_HEARTBEAT_FILE": str(heartbeat), "PYTHONPATH": os.pathsep.join([str(BACKEND), *extra_path]), "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run([sys.executable, "-S", *(code or ("-m", "jhp.worker.heartbeat"))], env=env, capture_output=True, text=True,
                          timeout=60, check=False)


@pytest.mark.parametrize(("content", "exit_code"), [("fresh", 0), ("stale", 1), ("garbage", 1), (None, 1)])
def test_probe_exit_code_follows_the_heartbeat(tmp_path, content, exit_code):
    heartbeat = tmp_path / "hb"
    now = int(time.time())
    if content is not None:
        heartbeat.write_text({"fresh": str(now), "stale": str(now - 91)}.get(content, content), encoding="ascii")
    result = probe(heartbeat)
    assert result.returncode == exit_code, result.stderr


def test_probe_skips_a_sitecustomize_on_the_path(tmp_path):
    """The e2e stack has one that imports the whole app: it made every probe take 4 to 6 s."""
    (tmp_path / "sitecustomize.py").write_text("raise SystemExit(7)", encoding="utf-8")
    heartbeat = tmp_path / "hb"
    heartbeat.write_text(str(int(time.time())), encoding="ascii")
    assert probe(heartbeat, extra_path=(str(tmp_path),)).returncode == 0


def test_probe_does_not_import_the_app(tmp_path):
    result = probe(tmp_path / "hb", "-c", "import sys, jhp.worker.heartbeat; print('\\n'.join(sys.modules))")
    assert result.returncode == 0, result.stderr
    loaded = result.stdout.split()
    assert "jhp.worker.heartbeat" in loaded
    assert [m for m in loaded if m.startswith(HEAVY)] == []


# The heartbeat goes stale after 90 s, but one task may wait 180 s for a model: the beat runs beside the tick.
class SlowTick:
    """A tick that awaits like a model call does; `advance` is what the task queue reports when it takes a task."""

    def __init__(self, steps, advance=lambda: None):
        self.steps, self.advance = steps, advance

    async def tick(self):
        for _ in range(self.steps):
            await asyncio.sleep(0.02)
            self.advance()

    async def shutdown(self):
        return None


class CountingWorker(Worker):
    beats = 0

    def beat(self):
        self.beats += 1
        super().beat()


def serve_once(tmp_path, service_for, stuck_after):
    worker = CountingWorker(tmp_path / "hb", tick=0, beat_every=0.01, stuck_after=stuck_after)
    asyncio.run(serve(worker, service_for(worker), max_ticks=1))
    return worker.beats


def test_the_heartbeat_is_refreshed_while_a_tick_waits_for_a_model(tmp_path):
    assert serve_once(tmp_path, lambda worker: SlowTick(10), stuck_after=60) >= 5


def test_a_tick_that_stops_making_progress_lets_the_heartbeat_go_stale(tmp_path):
    assert serve_once(tmp_path, lambda worker: SlowTick(15), stuck_after=0.0) <= 2


def test_each_task_taken_from_the_queue_counts_as_progress(tmp_path):
    """20 slow tasks in one tick are a busy worker, not a stuck one."""
    assert serve_once(tmp_path, lambda worker: SlowTick(20, worker.progress), stuck_after=0.1) >= 10


def test_the_stuck_limit_is_longer_than_the_longest_task():
    assert STUCK_AFTER_S > TASK_TIMEOUT_S > MAX_HEARTBEAT_AGE_S


def test_build_service_reports_each_claimed_task(engine, tmp_path):
    calls = []
    service = build_service(engine, tmp_path, progress=lambda: calls.append(1))
    with engine.begin() as conn:
        for _ in range(2):
            conn.execute(insert(tables.tasks).values(kind="no_such_kind", payload="{}", status="queued",
                                                     created_at="2026-12-09T06:00:00Z"))
    asyncio.run(service.queue.drain())
    assert len(calls) == 2
