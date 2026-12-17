"""Render spool watcher (WP0 stub: creates the spool layout and idles; WP5 implements contract A7).

Runs with network_mode: none, a read-only root and only the jhp_spool volume.
Standard library only.
"""
from __future__ import annotations

import os
import signal
import sys
import time
from pathlib import Path

POLL_SECONDS = 0.5
SPOOL = Path(os.environ.get("JHP_SPOOL_DIR", "/var/spool/jhp"))
HEARTBEAT = Path(os.environ.get("JHP_HEARTBEAT_FILE", "/tmp/render.heartbeat"))
MAX_HEARTBEAT_AGE_S = 30
SPOOL_DIRS = ("in", "work", "out")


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
        while self.running and (max_polls is None or polls < max_polls):
            self.heartbeat.write_text(str(int(time.time())), encoding="ascii")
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
