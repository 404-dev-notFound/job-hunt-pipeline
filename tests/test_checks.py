"""Tests for scripts/check_{trademark,notices,egress,bundle_urls}.py, plus the live repository results."""
from pathlib import Path

import pytest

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


def test_trademark_allows_only_the_exact_import_format_token(tmp_path):
    _write(tmp_path, "backend/contracts/schema.sql", "CHECK(scorer IN ('rules','import_career_ops'))\n")
    assert check_trademark.find_hits(tmp_path) == []
    _write(tmp_path, "backend/contracts/other.sql", f"-- {SEEDED} import\n")
    _write(tmp_path, "backend/jhp/x.py", "IMPORTER = 'import_careerops'\n")
    assert check_trademark.find_hits(tmp_path) == ["backend/contracts/other.sql:1", "backend/jhp/x.py:1"]


def test_trademark_skips_binary_and_dependency_dirs(tmp_path):
    (tmp_path / "blob.bin").write_bytes(b"\xff\xfe\x00" + SEEDED.encode())
    _write(tmp_path, "frontend/node_modules/pkg/index.js", SEEDED)
    assert check_trademark.find_hits(tmp_path) == []


def test_trademark_repository_is_clean():
    assert check_trademark.find_hits(ROOT) == []


# --------------------------------------------------------------------------- notices

def test_the_licence_that_ships_in_the_scanner_image_matches_third_party():
    assert (ROOT / "scanner/vendor/LICENSE").read_bytes() == (ROOT / "third_party" / SEEDED / "LICENSE").read_bytes()


def test_the_app_image_ships_the_notices():
    dockerfile, ignore = ((ROOT / name).read_text(encoding="utf-8") for name in ("Dockerfile", ".dockerignore"))
    assert "COPY --chmod=0755 LICENSE NOTICE /app/licenses/" in dockerfile
    assert "COPY --chmod=0755 third_party/ /app/licenses/third_party/" in dockerfile
    assert {"!LICENSE", "!NOTICE", "!third_party/"} <= set(ignore.splitlines())
    assert "license: true," in (ROOT / "frontend/vite.config.ts").read_text(encoding="utf-8")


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


@pytest.mark.parametrize("header", ["Derived from upstream (c) A. Author, MIT.", "Derived in part from the upstream (c) A. Author"])
def test_notices_recognises_the_headers_this_repository_uses(tmp_path, header):
    _write(tmp_path, "backend/jhp/x.py", f'"""A module.\n\n{header}\n"""\n')
    assert check_notices.problems(tmp_path) == ["backend/jhp/x.py: derived file not listed in NOTICE or docs/ATTRIBUTION.md"]


def test_notices_ignores_our_own_older_code_and_plain_prose(tmp_path):
    _write(tmp_path, "backend/jhp/x.py", '"""Derived from the legacy tracker (same author)."""\n')
    _write(tmp_path, "backend/jhp/y.py", "# The id is derived from the public key.\n")
    assert check_notices.problems(tmp_path) == []


def test_notices_reads_brace_lists_and_folders_exactly(tmp_path):
    for name in ("a/one.py", "a/two.py", "a/three.py", "lib/deep/four.py", "library/five.py"):
        _write(tmp_path, name, "# Derived from upstream (c) A. Author, MIT\n")
    _write(tmp_path, "NOTICE", "Used in: a/{one,two}.py, lib/, and xa/three.py.\n")
    assert [line.split(":")[0] for line in check_notices.problems(tmp_path)] == ["a/three.py", "library/five.py"]


def test_notices_sees_the_derived_files_of_this_repository():
    found = check_notices.derived_files(ROOT)
    assert {"backend/jhp/domain/url_key.py", "backend/jhp/domain/filters.py", "scanner/vendor/lib/url-key.mjs"} <= set(found)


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
    assert "backend/jhp/api/routers/sneaky.py:1: dynamic import (__import__) outside jhp.api.app" in hits
    assert not any(h.startswith("backend/jhp/api/app.py") for h in hits)
    assert check_egress.main([str(tmp_path)]) == 1


def _api(tmp_path, router_source):
    _write(tmp_path, "backend/jhp/__init__.py", "")
    _write(tmp_path, "backend/jhp/api/__init__.py", "")
    _write(tmp_path, "backend/jhp/api/routers/__init__.py", "")
    _write(tmp_path, "backend/jhp/api/routers/r.py", router_source)


def test_egress_follows_first_party_helpers_transitively(tmp_path):
    _api(tmp_path, "from jhp.util import fetch\n")
    _write(tmp_path, "backend/jhp/util/__init__.py", "from jhp.util.net import get as fetch\n")
    _write(tmp_path, "backend/jhp/util/net.py", "import httpx\n\ndef get(url):\n    return httpx.get(url)\n")
    hits = check_egress.find_hits(tmp_path)
    assert "backend/jhp/util/net.py:1: imports httpx" in hits
    assert all(h.startswith("backend/jhp/util/net.py") for h in hits)


def test_egress_follows_relative_and_contracts_imports(tmp_path):
    _api(tmp_path, "from . import helper\nfrom contracts import leaky\n")
    _write(tmp_path, "backend/jhp/api/routers/helper.py", "from ..deep import thing\n")
    _write(tmp_path, "backend/jhp/api/deep.py", "import subprocess\nthing = 1\n")
    _write(tmp_path, "backend/contracts/__init__.py", "")
    _write(tmp_path, "backend/contracts/leaky.py", "import requests\n")
    hits = check_egress.find_hits(tmp_path)
    assert "backend/jhp/api/deep.py:1: imports subprocess" in hits
    assert "backend/contracts/leaky.py:1: imports requests" in hits


def test_egress_ignores_modules_outside_the_api_closure(tmp_path):
    _api(tmp_path, "X = 1\n")
    _write(tmp_path, "backend/jhp/worker/net.py", "import httpx\n")
    assert check_egress.find_hits(tmp_path) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("import asyncio\nasync def f():\n    await asyncio.open_connection('x', 1)\n", "uses asyncio.open_connection"),
        ("from asyncio import open_connection\n", "imports asyncio.open_connection"),
        ("async def f(loop):\n    await loop.create_connection(None, 'x', 1)\n", "uses loop.create_connection"),
        ("import os\nos.system('curl x')\n", "uses os.system"),
        ("import os\nos.popen('curl x')\n", "uses os.popen"),
        ("from os import system\n", "imports os.system"),
        ("import ctypes\n", "imports ctypes"),
        ("import multiprocessing\n", "imports multiprocessing"),
        ("import pty\n", "imports pty"),
        ("import subprocess\n", "imports subprocess"),
        ("import urllib\nurllib.request.urlopen('x')\n", "uses urllib.request.urlopen"),
        ("import importlib\nm = importlib.import_module('httpx')\n", "imports httpx"),
    ],
)
def test_egress_flags_process_ffi_and_socket_escapes(tmp_path, source, expected):
    _api(tmp_path, source)
    hits = check_egress.find_hits(tmp_path)
    assert any(h.startswith("backend/jhp/api/routers/r.py:") and h.endswith(expected) for h in hits), hits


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
