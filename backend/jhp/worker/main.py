"""Worker entry point (WP0 stub: idle loop with a heartbeat; WP6 owns this file from Wave 1).

The heartbeat file lets the compose healthcheck tell a live worker from a hung one
without opening any port.
"""
from __future__ import annotations

import os
import signal
import sys
import time
from pathlib import Path

TICK_SECONDS = 30
HEARTBEAT = Path(os.environ.get("JHP_HEARTBEAT_FILE", "/tmp/worker.heartbeat"))
MAX_HEARTBEAT_AGE_S = 3 * TICK_SECONDS


class Worker:
    def __init__(self, heartbeat: Path = HEARTBEAT, tick: float = TICK_SECONDS) -> None:
        self.heartbeat = heartbeat
        self.tick = tick
        self.running = True

    def stop(self, *_: object) -> None:
        self.running = False

    def beat(self) -> None:
        self.heartbeat.write_text(str(int(time.time())), encoding="ascii")

    def run(self, max_ticks: int | None = None) -> int:
        ticks = 0
        while self.running and (max_ticks is None or ticks < max_ticks):
            self.beat()
            ticks += 1
            deadline = time.monotonic() + self.tick
            while self.running and time.monotonic() < deadline and (max_ticks is None or ticks < max_ticks):
                time.sleep(min(1.0, self.tick))
        return ticks


def heartbeat_is_fresh(heartbeat: Path = HEARTBEAT, max_age_s: float = MAX_HEARTBEAT_AGE_S) -> bool:
    try:
        return time.time() - int(heartbeat.read_text(encoding="ascii")) <= max_age_s
    except (OSError, ValueError):
        return False


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["--healthcheck"]:
        return 0 if heartbeat_is_fresh(HEARTBEAT) else 1
    worker = Worker()
    signal.signal(signal.SIGTERM, worker.stop)
    signal.signal(signal.SIGINT, worker.stop)
    worker.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
