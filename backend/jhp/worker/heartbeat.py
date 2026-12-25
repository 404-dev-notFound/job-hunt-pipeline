"""The worker's heartbeat file, and the compose healthcheck that reads it: `python -m jhp.worker.heartbeat`.

Standard library only, on purpose: the probe is a new process every minute, and importing the app takes 2 to 3 seconds
of its 5 second limit on an idle machine (more on a busy one, which then marks a working worker unhealthy).
"""
from __future__ import annotations

import os
import time
from pathlib import Path

TICK_SECONDS = 30
HEARTBEAT = Path(os.environ.get("JHP_HEARTBEAT_FILE", "/tmp/worker.heartbeat"))
MAX_HEARTBEAT_AGE_S = 3 * TICK_SECONDS


def heartbeat_is_fresh(heartbeat: Path = HEARTBEAT, max_age_s: float = MAX_HEARTBEAT_AGE_S) -> bool:
    try:
        return time.time() - int(heartbeat.read_text(encoding="ascii")) <= max_age_s
    except (OSError, ValueError):
        return False


if __name__ == "__main__":
    raise SystemExit(0 if heartbeat_is_fresh() else 1)
