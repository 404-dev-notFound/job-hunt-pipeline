"""Print the login link for the web UI, or rotate the access token.

    docker compose exec api python -m jhp.access_main            # print http://127.0.0.1:8765/#access=<token>
    docker compose exec api python -m jhp.access_main --rotate   # revoke every issued token and cookie, print the new link
    docker compose restart api                                   # the running api picks the new token up on restart

The link carries the token in the URL fragment (never sent to the server or written to logs); the UI exchanges it
for an HttpOnly SameSite=Strict cookie via POST /api/session. The token is deterministic (HKDF of master.key and a
generation counter), so logging out only clears the cookie: rotation is the revocation path. Only a process that can
read master.key (api, worker) can print it; the scanner cannot.
"""
from __future__ import annotations

import argparse
import sys

from jhp.core import crypto
from jhp.core.config import load_config
from jhp.db.bootstrap import open_services


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print the UI login link; --rotate revokes every issued access token.")
    parser.add_argument("--rotate", action="store_true", help="invalidate all issued tokens and cookies")
    args = parser.parse_args(argv)
    config = load_config()
    try:
        master_key = crypto.load_master_key(config.master_key_file)
    except crypto.MasterKeyError as exc:
        sys.stderr.write(f"access: {exc}\n")
        return 1
    generation = 1
    if config.db_path.exists():
        services = open_services(config)
        try:
            if args.rotate:
                services.secrets.rotate_access_token()
            generation = services.secrets.access_generation()
        finally:
            services.close()
    elif args.rotate:
        sys.stderr.write("access: no database yet; start the api once first\n")
        return 1
    sys.stdout.write(f"{config.public_origin}/#access={crypto.access_token(master_key, generation)}\n")
    if args.rotate:
        sys.stderr.write("access: old tokens are revoked; run `docker compose restart api` to apply\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
