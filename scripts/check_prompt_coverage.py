"""Fail unless every contract prompt has exactly one versioned template that carries the shared
"Untrusted External Content" block, and no template exists without a contract output model.

Usage: python scripts/check_prompt_coverage.py [ROOT]     exit 0 clean, 1 on any problem
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

VERSION_RE = re.compile(r"\{#\s*prompt_version:\s*([a-z_]+)-v(\d+)\s*#\}")
PARTIAL = "_untrusted.j2"
HEADING = "## Untrusted External Content"


def problems(root: Path) -> list[str]:
    sys.path.insert(0, str(root / "backend"))
    from contracts.ports import PROMPT_OUTPUT_MODELS

    prompts = root / "backend" / "jhp" / "llm" / "prompts"
    found: list[str] = []
    partial = prompts / PARTIAL
    if not partial.is_file() or HEADING not in partial.read_text(encoding="utf-8"):
        found.append(f"{PARTIAL} missing or without the '{HEADING}' heading")
    templates = {p.stem: p for p in prompts.glob("*.j2") if not p.name.startswith("_")}
    for name in sorted(PROMPT_OUTPUT_MODELS):
        path = templates.get(name)
        if path is None:
            found.append(f"prompt {name!r} has no template")
            continue
        text = path.read_text(encoding="utf-8")
        match = VERSION_RE.search(text)
        if match is None or match.group(1) != name:
            found.append(f"{path.name}: missing or mismatched prompt_version header (expected {name}-vN)")
        if f'include "{PARTIAL}"' not in text:
            found.append(f"{path.name}: does not include the shared untrusted-content block")
    found += [f"{n}.j2 has no entry in PROMPT_OUTPUT_MODELS" for n in sorted(set(templates) - set(PROMPT_OUTPUT_MODELS))]
    return found


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    root = Path(args[0]).resolve() if args else Path.cwd()
    issues = problems(root)
    for issue in issues:
        print(f"prompt coverage: {issue}")
    return 1 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
