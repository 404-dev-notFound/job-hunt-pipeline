"""Tests for the exact-match URL allowlist of scripts/check_bundle_urls.py (WP0 privacy control, LFD 6.1)."""
import json
from pathlib import Path

import pytest

import check_bundle_urls as cbu

ROOT = Path(__file__).resolve().parent.parent
REACT_JS = 'function o(e){var t=`https://react.dev/errors/`+e;return t}'
REACT_CTX = r"var \w+=`https://react\.dev/errors/`\+\w+;"


def _entry(**overrides):
    entry = {"url": "https://react.dev/errors/", "context": REACT_CTX, "library": "react-dom",
             "reason": "React builds an error-message link; it is a string, never fetched."}
    entry.update(overrides)
    return entry


def _allowlist(tmp_path: Path, *entries) -> Path:
    path = tmp_path / "allow.json"
    path.write_text(json.dumps({"version": 1, "entries": list(entries)}), encoding="utf-8")
    return path


def _dist(tmp_path: Path, files: dict[str, str], declared: tuple[str, ...] = ()) -> Path:
    dist = tmp_path / "app" / "dist"
    for rel, text in files.items():
        (dist / rel).parent.mkdir(parents=True, exist_ok=True)
        (dist / rel).write_text(text, encoding="utf-8")
    (dist.parent / "package.json").write_text(
        json.dumps({"dependencies": dict.fromkeys(declared, "1.0.0")}), encoding="utf-8")
    return dist


def _run(dist: Path, allow: Path, capsys):
    code = cbu.main(["--allowlist", str(allow), str(dist)])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


# ------------------------------------------------------------------ a listed URL passes, and is reported
def test_listed_url_in_its_context_passes_and_is_printed(tmp_path, capsys):
    dist = _dist(tmp_path, {"assets/index-AB12.js": REACT_JS}, ("react-dom",))
    code, out, err = _run(dist, _allowlist(tmp_path, _entry()), capsys)
    assert code == 0, err
    assert "https://react.dev/errors/" in out and "react-dom" in out and "x1" in out


# ------------------------------------------------------------------ everything else fails
def test_unlisted_url_fails(tmp_path, capsys):
    dist = _dist(tmp_path, {"assets/index-AB12.js": REACT_JS + 'fetch("https://cdn.example.com/x.js")'}, ("react-dom",))
    code, _, err = _run(dist, _allowlist(tmp_path, _entry()), capsys)
    assert code == 1 and "https://cdn.example.com/x.js" in err


def test_listed_url_with_a_different_path_fails(tmp_path, capsys):
    text = 'var t=`https://react.dev/errors/evil/collect`+e;'
    dist = _dist(tmp_path, {"assets/index-AB12.js": text}, ("react-dom",))
    code, _, err = _run(dist, _allowlist(tmp_path, _entry()), capsys)
    assert code == 1 and "https://react.dev/errors/evil/collect" in err


def test_listed_url_on_a_lookalike_host_fails(tmp_path, capsys):
    text = 'var t=`https://react.dev.evil.example/errors/`+e;'
    dist = _dist(tmp_path, {"assets/index-AB12.js": text}, ("react-dom",))
    code, _, err = _run(dist, _allowlist(tmp_path, _entry()), capsys)
    assert code == 1 and "react.dev.evil.example" in err


def test_listed_url_outside_its_code_context_fails(tmp_path, capsys):
    text = 'navigator.sendBeacon("https://react.dev/errors/", data);'
    dist = _dist(tmp_path, {"assets/index-AB12.js": text}, ("react-dom",))
    code, _, err = _run(dist, _allowlist(tmp_path, _entry()), capsys)
    assert code == 1 and "https://react.dev/errors/" in err


def test_url_in_first_party_chunk_fails_even_when_listed_for_the_vendor_chunk(tmp_path, capsys):
    entry = _entry(files=["assets/index-*.js"])
    files = {"assets/index-AB12.js": REACT_JS, "assets/JobsPage-CD34.js": REACT_JS}
    dist = _dist(tmp_path, files, ("react-dom",))
    code, _, err = _run(dist, _allowlist(tmp_path, entry), capsys)
    assert code == 1
    assert "assets/JobsPage-CD34.js: https://react.dev/errors/" in err
    assert "assets/index-AB12.js" not in err


def test_first_party_external_url_fails(tmp_path, capsys):
    dist = _dist(tmp_path, {"assets/JobsPage-CD34.js": 'const u="https://api.example.net/v1";'})
    code, _, err = _run(dist, _allowlist(tmp_path), capsys)
    assert code == 1 and "assets/JobsPage-CD34.js: https://api.example.net/v1" in err


def test_loopback_origin_with_userinfo_trick_fails(tmp_path, capsys):
    text = 'a="http://127.0.0.1:8765/api";b="http://localhost:8765@evil.example/";'
    dist = _dist(tmp_path, {"assets/index-AB12.js": text})
    code, _, err = _run(dist, _allowlist(tmp_path), capsys)
    assert code == 1 and "evil.example" in err and "127.0.0.1:8765/api" not in err


def test_unknown_w3_url_fails_but_namespace_identifiers_pass(tmp_path, capsys):
    ok = '<svg xmlns="http://www.w3.org/2000/svg" xmlns:x="http://www.w3.org/1999/xlink">'
    dist = _dist(tmp_path, {"index.html": ok})
    assert _run(dist, _allowlist(tmp_path), capsys)[0] == 0
    dist = _dist(tmp_path / "b", {"index.html": ok + '<script src="https://www.w3.org/x.js">'})
    assert _run(dist, _allowlist(tmp_path), capsys)[0] == 1


# ------------------------------------------------------------------ stale entries fail, so the list cannot rot
def test_stale_entry_for_a_declared_package_fails(tmp_path, capsys):
    dist = _dist(tmp_path, {"assets/index-AB12.js": "console.log(1)"}, ("react-dom",))
    code, _, err = _run(dist, _allowlist(tmp_path, _entry()), capsys)
    assert code == 1 and "STALE" in err and "https://react.dev/errors/" in err


def test_entry_for_a_package_the_app_does_not_declare_is_dormant_not_stale(tmp_path, capsys):
    dist = _dist(tmp_path, {"index.html": "<p>stub</p>"})
    code, out, err = _run(dist, _allowlist(tmp_path, _entry()), capsys)
    assert code == 0, err
    assert "dormant" in out


def test_stale_context_that_no_longer_matches_fails(tmp_path, capsys):
    dist = _dist(tmp_path, {"assets/index-AB12.js": 'x="https://react.dev/errors/"'}, ("react-dom",))
    code, _, err = _run(dist, _allowlist(tmp_path, _entry()), capsys)
    assert code == 1 and "https://react.dev/errors/" in err and "STALE" in err


# ------------------------------------------------------------------ invalid allowlist entries are refused
@pytest.mark.parametrize("bad", [
    {"url": "react.dev"},
    {"url": "https://*.react.dev/errors/"},
    {"url": "https://react.dev/errors/*"},
    {"url": "react.dev/errors/"},
    {"context": ".*"},
    {"context": r"https://react\.dev/errors/"},
    {"context": "("},
    {"context": ""},
    {"context": "x" * 400},
    {"reason": ""},
    {"reason": "  "},
    {"reason": "two\nlines"},
    {"library": ""},
    {"files": ["*"]},
    {"files": ["**/*.js"]},
    {"files": ["../x.js"]},
    {"files": "assets/index-*.js"},
    {"extra": "field"},
], ids=lambda b: next(iter(b)) + ":" + str(next(iter(b.values())))[:12])
def test_invalid_allowlist_entry_is_refused(tmp_path, capsys, bad):
    dist = _dist(tmp_path, {"assets/index-AB12.js": REACT_JS}, ("react-dom",))
    code, _, err = _run(dist, _allowlist(tmp_path, _entry(**bad)), capsys)
    assert code == 1 and "allowlist" in err


@pytest.mark.parametrize("missing", ["url", "context", "library", "reason"])
def test_entry_missing_a_required_field_is_refused(tmp_path, capsys, missing):
    entry = _entry()
    del entry[missing]
    dist = _dist(tmp_path, {"assets/index-AB12.js": REACT_JS}, ("react-dom",))
    code, _, err = _run(dist, _allowlist(tmp_path, entry), capsys)
    assert code == 1 and "allowlist" in err


def test_domain_only_entry_with_a_loose_context_is_refused(tmp_path, capsys):
    loose = _entry(url="https://github.com", context=r"https://github\.com\b", library="x")
    dist = _dist(tmp_path, {"assets/index-AB12.js": 'a="https://github.com/evil/repo"'})
    code, _, err = _run(dist, _allowlist(tmp_path, loose), capsys)
    assert code == 1 and "allowlist" in err


def test_domain_only_entry_cannot_cover_other_paths_on_that_domain(tmp_path, capsys):
    narrow = _entry(url="https://tailwindcss.com", library="tailwindcss",
                    context=r"/\*! tailwindcss v[\d.]+ \| MIT License \| https://tailwindcss\.com \*/")
    banner = '/*! tailwindcss v4.3.5 | MIT License | https://tailwindcss.com */'
    dist = _dist(tmp_path, {"assets/a.css": banner + 'a{background:url(https://tailwindcss.com/track.gif)}'},
                 ("tailwindcss",))
    code, _, err = _run(dist, _allowlist(tmp_path, narrow), capsys)
    assert code == 1 and "https://tailwindcss.com/track.gif" in err


def test_context_that_barely_exceeds_the_url_is_refused_at_match_time(tmp_path, capsys):
    thin = _entry(context=r"`https://react\.dev/errors/`")
    dist = _dist(tmp_path, {"assets/index-AB12.js": REACT_JS}, ("react-dom",))
    code, _, err = _run(dist, _allowlist(tmp_path, thin), capsys)
    assert code == 1 and "https://react.dev/errors/" in err and "STALE" in err


def test_duplicate_entries_and_malformed_files_are_refused(tmp_path, capsys):
    dist = _dist(tmp_path, {"assets/index-AB12.js": REACT_JS}, ("react-dom",))
    assert _run(dist, _allowlist(tmp_path, _entry(), _entry()), capsys)[0] == 1
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    assert _run(dist, broken, capsys)[0] == 1
    assert _run(dist, tmp_path / "absent.json", capsys)[0] == 1
    wrong = tmp_path / "wrong.json"
    wrong.write_text(json.dumps({"version": 2, "entries": []}), encoding="utf-8")
    assert _run(dist, wrong, capsys)[0] == 1
    wrong.write_text(json.dumps([_entry()]), encoding="utf-8")
    assert _run(dist, wrong, capsys)[0] == 1


# ------------------------------------------------------------------ the real allowlist file
def test_shipped_allowlist_is_valid_and_every_entry_is_narrow():
    entries = cbu.load_allowlist(cbu.ALLOWLIST_PATH)
    assert entries, "the allowlist must list the vendored-library strings"
    for entry in entries:
        assert entry.url.startswith(("https://", "http://", "//")) and "*" not in entry.url
        assert entry.reason and entry.library and entry.context.pattern


def test_shipped_allowlist_never_allows_a_whole_domain():
    banned_hosts = ("github.com", "react.dev", "reactrouter.com", "tailwindcss.com", "localhost")
    for entry in cbu.load_allowlist(cbu.ALLOWLIST_PATH):
        host = entry.url.split("//", 1)[-1].split("/", 1)[0]
        if host in banned_hosts:
            assert entry.context.search(entry.url) is None, "a bare-domain entry needs a surrounding-code context"


def test_shipped_allowlist_matches_the_vendored_library_strings(tmp_path, capsys):
    """Each real-world occurrence (as emitted by the WP7 Vite build) is covered by exactly the intended entry."""
    js = (
        "var t=`https://react.dev/errors/`+e;if(1<arguments.length){t+=`?args[]=`+encodeURIComponent(1)}"
        "let r=`http://localhost`;t&&(r=t.location.origin);"
        "var Ke=new URL(`http://localhost`);"
        "function Lt(e,t){if(typeof e!=`string`||!/^https?:\\/\\//i.test(e))return null;let n}"
        "function Pi(e){return`${e} must be used within a data router.  See "
        "https://reactrouter.com/en/main/routers/picking-a-router.`}"
        'throw Error("You cannot use a browser to support Internet Explorer 11, we recommend you load a polyfill '
        'such as https://github.com/ungap/url-search-params.");'
    )
    css = "/*! tailwindcss v4.3.5 | MIT License | https://tailwindcss.com */\n@layer properties{}"
    dist = _dist(tmp_path, {"assets/index-AB12.js": js, "assets/index-CD34.css": css},
                 ("react-dom", "react-router", "tailwindcss"))
    code, out, err = _run(dist, cbu.ALLOWLIST_PATH, capsys)
    assert code == 0, err
    for url in ("https://react.dev/errors/", "http://localhost", "//i.test(e",
                "https://reactrouter.com/en/main/routers/picking-a-router.",
                "https://github.com/ungap/url-search-params.", "https://tailwindcss.com"):
        assert url in out


def test_shipped_allowlist_rejects_the_same_domains_elsewhere(tmp_path, capsys):
    js = 'fetch("https://github.com/ungap/other");img.src="https://react.dev/x.png";u="http://localhost/api"'
    dist = _dist(tmp_path, {"assets/index-AB12.js": js}, ())
    code, _, err = _run(dist, cbu.ALLOWLIST_PATH, capsys)
    assert code == 1
    for url in ("https://github.com/ungap/other", "https://react.dev/x.png", "http://localhost/api"):
        assert url in err


def test_default_allowlist_applies_when_no_flag_is_given(tmp_path):
    dist = _dist(tmp_path, {"assets/index-AB12.js": 'fetch("https://cdn.example.com/x.js")'})
    assert cbu.find_hits(dist) == ["assets/index-AB12.js: https://cdn.example.com/x.js"]
    assert cbu.main([str(dist)]) == 1
