"""POST /api/sources/custom: an entry must not name an address the scanner has to refuse later."""
import json

import pytest

from jhp.sources.entry_check import entry_problem
from jhp.sources.seeds import find_seed_file

METADATA = "https://169.254.169.254/latest/meta-data/"


@pytest.mark.parametrize("entry", [
    {"careers_url": METADATA}, {"careers_url": "https://169.254.169.254:443/"}, {"api": "https://127.0.0.1/x"}, {"api": "https://[::1]/"},
    {"careers_url": "http://careers.example.com/"}, {"careers_url": "https://careers.example.com:8443/"},
    {"careers_url": "https://user:pw@careers.example.com/"}, {"careers_url": "https://localhost/"}, {"careers_url": "https://scanner/"},
    {"careers_url": "https://host.docker.internal/"}, {"careers_url": "https://router.lan/"}, {"careers_url": "https://wiki.corp./"},
    {"careers_url": "https://metadata.google.internal/"}, {"careers_url": "https://2130706433/"}, {"careers_url": "https://0x7f.1/"},
    {"careers_url": "169.254.169.254/latest"}, {"careers_url": "file:///etc/passwd"}, {"careers_url": "javascript:alert(1)"},
    {"careers_url": "//169.254.169.254/"}, {"careers_url": " " + METADATA}, {"careers_url": ""},
    {"rss": {"url": "http://feeds.example.com/a.xml"}}, {"json_api": {"url": METADATA}}, {"pages": [["x", METADATA]]},
    {"json_api": {"url": "https://api.example.com/", "link": "https://127.0.0.1/{slug}"}}, {"json_api": {"link": "https://{host}/x"}},
    {"json_api": {"link": "//10.0.0.1/{slug}"}}, {"eightfold_host": "169.254.169.254"}, {"eightfold_host": "worker"},
])
def test_refuses_addresses_that_are_not_public_https(entry):
    assert entry_problem(entry)


@pytest.mark.parametrize("entry", [
    {}, {"slug": "acme"}, {"careers_url": "https://careers.example.com/jobs?q=ml"}, {"eightfold_host": "careers.example.com"},
    {"rss": {"url": "https://feeds.example.com/a.xml", "max_pages": 3}},
    {"json_api": {"url": "https://api.example.com/jobs", "link": "https://www.example.com/job/{slug}", "title": "{title}"}},
    {"json_api": {"url": "https://api.example.com/jobs", "link": "/job/{slug}"}},
    {"html_list": {"item": "li.job a:hover", "link_pattern": "/jobs/", "link": ".t a"}}, {"google": {"queries": ["c++: senior"]}},
])
def test_accepts_the_shapes_providers_use(entry):
    assert entry_problem(entry) is None


def test_every_shipped_seed_entry_would_be_accepted():
    entries = [r["config"]["entry"] for r in json.loads(find_seed_file().read_text(encoding="utf-8"))["sources"]]
    assert len(entries) > 200 and [(e, entry_problem(e)) for e in entries if entry_problem(e)] == []


def test_the_message_never_echoes_the_value():
    assert "169.254" not in entry_problem({"careers_url": METADATA})
