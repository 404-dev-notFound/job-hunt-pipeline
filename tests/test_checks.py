"""Tests for scripts/check_{trademark,notices,egress,bundle_urls}.py, plus the live repository results."""
from pathlib import Path

import check_bundle_urls
import check_egress
import check_notices
import check_trademark

ROOT = Path(__file__).resolve().parent.parent
SEEDED = "career" + "-ops"  # built at runtime so this file's own text is not the seeded case


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# --------------------------------------------------------------------------- trademark

def test_trademark_flags_seeded_string(tmp_path):
    _write(tmp_path, "frontend/src/title.ts", f'export const TITLE = "{SEEDED} for you";\n')
    _write(tmp_path, "scanner/ua.mjs", "export const UA = 'Careerops-Scanner/1.0';\n")
    assert check_trademark.find_hits(tmp_path) == ["frontend/src/title.ts:1", "scanner/ua.mjs:1"]
    assert check_trademark.main([str(tmp_path)]) == 1


def test_trademark_allows_attribution_places(tmp_path):
    _write(tmp_path, "NOTICE", f"Portions from {SEEDED}.\n")
    _write(tmp_path, "third_party/upstream/LICENSE", f"{SEEDED} MIT\n")
    _write(tmp_path, "docs/ATTRIBUTION.md", f"{SEEDED}\n")
    _write(tmp_path, "scanner/vendor/providers/x.mjs", f"// {SEEDED}\n")
    assert check_trademark.find_hits(tmp_path) == []


def test_trademark_allows_derived_header_but_not_body(tmp_path):
    header = f"# SPDX-License-Identifier: MIT\n# Portions derived from {SEEDED} (upstream) @ f71ce045, path.\n"
    _write(tmp_path, "backend/jhp/domain/x.py", header + "VALUE = 1\n" * 12 + f"NAME = '{SEEDED}'\n")
    assert check_trademark.find_hits(tmp_path) == ["backend/jhp/domain/x.py:15"]


def test_trademark_skips_binary_and_dependency_dirs(tmp_path):
    (tmp_path / "blob.bin").write_bytes(b"\xff\xfe\x00" + SEEDED.encode())
    _write(tmp_path, "frontend/node_modules/pkg/index.js", SEEDED)
    assert check_trademark.find_hits(tmp_path) == []


def test_trademark_repository_is_clean():
    assert check_trademark.find_hits(ROOT) == []


# --------------------------------------------------------------------------- notices

def test_notices_flags_unlisted_derived_file_and_bare_third_party(tmp_path):
    _write(tmp_path, "backend/jhp/x.py", "# Portions derived from upstream (url) @ abc, path.\n")
    (tmp_path / "third_party" / "upstream").mkdir(parents=True)
    assert check_notices.problems(tmp_path) == [
        "backend/jhp/x.py: derived file not listed in NOTICE or docs/ATTRIBUTION.md",
        "third_party/upstream: missing LICENSE",
        "third_party/upstream: not named in NOTICE",
    ]
    assert check_notices.main([str(tmp_path)]) == 1


def test_notices_passes_when_listed(tmp_path):
    _write(tmp_path, "backend/jhp/x.py", "# Portions derived from upstream (url) @ abc, path.\n")
    _write(tmp_path, "third_party/upstream/LICENSE", "MIT\n")
    _write(tmp_path, "NOTICE", "upstream: backend/jhp/x.py\n")
    assert check_notices.problems(tmp_path) == []


def test_notices_repository_is_clean():
    assert check_notices.problems(ROOT) == []


# --------------------------------------------------------------------------- egress

def test_egress_flags_http_clients_in_api(tmp_path):
    _write(tmp_path, "backend/jhp/api/app.py", "import importlib\nfrom fastapi import FastAPI\n")
    _write(tmp_path, "backend/jhp/api/routers/bad.py", "import httpx\nfrom urllib import request\nimport socket\n")
    _write(tmp_path, "backend/jhp/api/routers/sneaky.py", "m = __import__('requests')\nimport importlib\n")
    hits = check_egress.find_hits(tmp_path)
    assert "backend/jhp/api/routers/bad.py:1: imports httpx" in hits
    assert "backend/jhp/api/routers/bad.py:2: imports urllib.request" in hits
    assert "backend/jhp/api/routers/bad.py:3: imports socket" in hits
    assert "backend/jhp/api/routers/sneaky.py:1: imports requests" in hits
    assert any("dynamic imports" in h for h in hits)
    assert not any(h.startswith("backend/jhp/api/app.py") for h in hits)
    assert check_egress.main([str(tmp_path)]) == 1


def test_egress_missing_package_fails_closed(tmp_path):
    assert check_egress.main([str(tmp_path)]) == 1


def test_egress_repository_api_is_clean():
    assert check_egress.find_hits(ROOT) == []


# --------------------------------------------------------------------------- bundle URLs

def test_bundle_urls_flags_third_party(tmp_path):
    _write(tmp_path, "assets/index.js", 'fetch("https://cdn.example.com/x.js");const s="//fonts.example.org/a.css";')
    _write(tmp_path, "index.html", '<svg xmlns="http://www.w3.org/2000/svg"></svg><a href="http://127.0.0.1:8765/">x</a>')
    hits = check_bundle_urls.find_hits(tmp_path)
    assert hits == ["assets/index.js: https://cdn.example.com/x.js", "assets/index.js: //fonts.example.org/a.css"]
    assert check_bundle_urls.main([str(tmp_path)]) == 1


def test_bundle_urls_clean_and_missing(tmp_path):
    _write(tmp_path, "dist/index.html", "<p>local only</p>")
    assert check_bundle_urls.main([str(tmp_path / "dist")]) == 0
    assert check_bundle_urls.main([str(tmp_path / "nope")]) == 1
