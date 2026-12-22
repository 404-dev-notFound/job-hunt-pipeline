"""contrib/ (T3, T4): off by default, never imported by the app, warnings first, golden bodies match the server schema."""
from __future__ import annotations

import json
import re
from pathlib import Path

from contracts.models import IngestPosting, NormalizedPosting, SourceTiers

ROOT = Path(__file__).resolve().parents[3]
CONTRIB = ROOT / "contrib"


def test_tiers_t3_and_t4_are_off_by_default():
    tiers = SourceTiers()
    assert (tiers.t2, tiers.t3, tiers.t4) == (False, False, False)


def test_nothing_in_the_app_imports_or_references_contrib_code():
    pattern = re.compile(r"\bcontrib[./\\]|from contrib|import contrib|linkedin-guest|profile-helper")
    offenders = [str(p.relative_to(ROOT)) for p in (ROOT / "backend" / "jhp").rglob("*.py") if pattern.search(p.read_text(encoding="utf-8"))]
    assert offenders == []


def test_images_and_compose_do_not_ship_contrib():
    ignore = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "*" in ignore and not any("contrib" in line for line in ignore), "default-deny build context, contrib never allowed"
    for name in ("Dockerfile", "compose.yaml"):
        assert "contrib" not in (ROOT / name).read_text(encoding="utf-8")


def test_every_contrib_readme_opens_with_the_plain_warning():
    for readme in (CONTRIB / "linkedin-guest" / "README.md", CONTRIB / "profile-helper" / "README.md", CONTRIB / "README.md"):
        head = " ".join(readme.read_text(encoding="utf-8").split("\n\n")[0:2]).lower()
        assert "terms" in head or "off by default" in head or "not implemented" in head, readme
    guest = (CONTRIB / "linkedin-guest" / "README.md").read_text(encoding="utf-8")
    assert guest.startswith("# linkedin-guest (T3): read this first")
    assert "Terms of Service" in guest.split("## What it does")[0] and "--i-accept-the-risk" in guest


def test_contrib_has_no_credential_or_cookie_handling_code():
    source = "\n".join(p.read_text(encoding="utf-8") for p in (CONTRIB / "linkedin-guest" / "src").glob("*.js"))
    assert not re.search(r"document\.cookie|Set-Cookie|\.cookie\b|localStorage|puppeteer|playwright|stealth|2captcha|proxy[-_ ]?(?:rotat|pool|list)|rotating", source, re.I)
    assert "credentials: \"omit\"" in source and "redirect: \"manual\"" in source


def test_guest_cli_golden_body_is_a_valid_contrib_ingest_posting():
    body = json.loads((CONTRIB / "linkedin-guest" / "test" / "golden" / "guest_cli_body.json").read_text(encoding="utf-8"))
    posting = IngestPosting.model_validate(body)
    assert posting.capture.method == "guest_cli" and posting.source == "linkedin"
    assert NormalizedPosting.from_ingest(posting).origin == "guest_cli"
