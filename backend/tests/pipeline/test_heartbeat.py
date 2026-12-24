"""The compose healthcheck runs this module every minute: it must stay cheap, so it may import the stdlib only."""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2]
HEAVY = ("sqlalchemy", "pydantic", "contracts", "asyncio", "jhp.db", "jhp.pipeline", "jhp.worker.main")


def probe(heartbeat: Path, *code: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "JHP_HEARTBEAT_FILE": str(heartbeat), "PYTHONPATH": str(BACKEND), "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run([sys.executable, *(code or ("-m", "jhp.worker.heartbeat"))], env=env, capture_output=True, text=True,
                          timeout=60, check=False)


@pytest.mark.parametrize(("content", "exit_code"), [("fresh", 0), ("stale", 1), ("garbage", 1), (None, 1)])
def test_probe_exit_code_follows_the_heartbeat(tmp_path, content, exit_code):
    heartbeat = tmp_path / "hb"
    now = int(time.time())
    if content is not None:
        heartbeat.write_text({"fresh": str(now), "stale": str(now - 91)}.get(content, content), encoding="ascii")
    result = probe(heartbeat)
    assert result.returncode == exit_code, result.stderr


def test_probe_does_not_import_the_app(tmp_path):
    result = probe(tmp_path / "hb", "-c", "import sys, jhp.worker.heartbeat; print('\\n'.join(sys.modules))")
    assert result.returncode == 0, result.stderr
    loaded = result.stdout.split()
    assert "jhp.worker.heartbeat" in loaded
    assert [m for m in loaded if m.startswith(HEAVY)] == []
