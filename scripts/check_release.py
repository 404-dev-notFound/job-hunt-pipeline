"""Gate of the release workflow: the tag, the app version and the changelog must agree.

Usage: python scripts/check_release.py TAG|--untagged [ROOT]

TAG is `vMAJOR.MINOR.PATCH`, optionally with a pre-release suffix (`v0.2.0-rc.1`). MAJOR.MINOR.PATCH must equal
`__version__` in backend/jhp/__init__.py and the version in scanner/package.json, and CHANGELOG.md must have a
`## [MAJOR.MINOR.PATCH]` section. TAG `--untagged` (dry run of the workflow) takes the version from the app instead,
so only the other files are compared with it. Prints `version=` and `prerelease=` lines for $GITHUB_OUTPUT.
Exit 0 when everything agrees, 1 (with the reasons on stderr) otherwise.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

NUMBER = r"(?:0|[1-9]\d*)"
TAG = re.compile(rf"v(?P<core>{NUMBER}\.{NUMBER}\.{NUMBER})(?P<pre>-[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*)?")
PY_VERSION = re.compile(r'^__version__ = "([^"]+)"$', re.MULTILINE)


UNTAGGED = "--untagged"


def read_app_version(root: Path) -> str | None:
    match = PY_VERSION.search((root / "backend/jhp/__init__.py").read_text(encoding="utf-8"))
    return match.group(1) if match else None


def problems(core: str, root: Path) -> list[str]:
    found = []
    app_version = read_app_version(root)
    if app_version != core:
        found.append(f"backend/jhp/__init__.py has version {app_version}, the tag says {core}")
    scanner_version = json.loads((root / "scanner/package.json").read_text(encoding="utf-8")).get("version")
    if scanner_version != core:
        found.append(f"scanner/package.json has version {scanner_version}, the tag says {core}")
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    if not re.search(rf"^## \[{re.escape(core)}\]", changelog, re.MULTILINE):
        found.append(f"CHANGELOG.md has no '## [{core}]' section")
    return found


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) not in (1, 2):
        sys.stderr.write("usage: check_release.py TAG|--untagged [ROOT]\n")
        return 1
    root = Path(args[1]) if len(args) == 2 else Path(".")
    tag = f"v{read_app_version(root)}" if args[0] == UNTAGGED else args[0]
    match = TAG.fullmatch(tag)
    if match is None:
        sys.stderr.write("release: the tag must look like v0.1.0 or v0.1.0-rc.1\n")
        return 1
    found = problems(match["core"], root)
    for line in found:
        sys.stderr.write(f"release: {line}\n")
    if found:
        return 1
    sys.stdout.write(f"version={match['core']}{match['pre'] or ''}\nprerelease={'true' if match['pre'] else 'false'}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
