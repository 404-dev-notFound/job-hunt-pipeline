"""Print the one-time login link for the web UI: `docker compose exec api python -m jhp.access_main`.

The link carries the access token in the URL fragment (never sent to the server or written to logs);
the UI exchanges it for an HttpOnly cookie via POST /api/session. Only the process that can read
master.key (api, worker) can print it: the scanner cannot.
"""
from __future__ import annotations

import sys

from jhp.core import crypto
from jhp.core.config import load_config


def main() -> int:
    config = load_config()
    try:
        token = crypto.access_token(crypto.load_master_key(config.master_key_file))
    except crypto.MasterKeyError as exc:
        sys.stderr.write(f"access: {exc}\n")
        return 1
    sys.stdout.write(f"{config.public_origin}/#access={token}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
