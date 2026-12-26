"""The link to a source's careers page: https only, whatever a custom entry or a seed note holds."""
import json

import pytest

from jhp.sources.links import careers_url
from jhp.sources.seeds import find_seed_file


@pytest.mark.parametrize(("provider", "entry", "evidence", "expected"), [
    ("workday", {"careers_url": "https://jobs.example.com/x"}, "https://other.example.com", "https://jobs.example.com/x"),
    ("lever", {"slug": "acme"}, None, "https://jobs.lever.co/acme"),
    ("teamtailor", {"slug": "acme"}, None, "https://acme.teamtailor.com/jobs"),
    ("greenhouse", {"slug": "a/../b"}, None, "https://job-boards.greenhouse.io/a%2F..%2Fb"),
    ("teamtailor", {"slug": "evil.example/x"}, None, None),
    (None, {"careers_url": "javascript:alert(1)"}, None, None),
    (None, {"careers_url": "http://jobs.example.com"}, "seen at https://jobs.example.com/a.", "https://jobs.example.com/a"),
    ("rss", {"slug": 7}, "no address here", None),
    (None, {}, None, None),
])
def test_careers_url(provider, entry, evidence, expected):
    assert careers_url(provider, entry, evidence) == expected


def test_every_shipped_source_has_a_careers_link():
    rows = json.loads(find_seed_file().read_text(encoding="utf-8"))["sources"]
    assert [r["name"] for r in rows if careers_url(r["provider"], r["config"]["entry"], r["evidence"]) is None] == []
