from __future__ import annotations

import pytest

from jhp.integrations.postings import PostingError, build_posting, client_id_for
from jhp.integrations.urls import clean_https_url, unwrap_google_redirect


@pytest.mark.parametrize("raw", [
    "http://jobs.example.com/a", "ftp://jobs.example.com/a", "javascript:alert(1)", "https://user:pw@jobs.example.com/a",
    "https://localhost/a", "https://127.0.0.1/a", "https://[::1]/a", "https://10.0.0.5/a", "https://intranet/a",
    "https://jobs.example.com:8443/a", "https://jobs.example.com/a b", "https://jobs.example.com/\x00",
    "https://exa mple.com/", "", "https://", "https://" + "a" * 2100 + ".com/",
])
def test_clean_https_url_rejects(raw):
    assert clean_https_url(raw) is None


def test_clean_https_url_normalises():
    assert clean_https_url("  HTTPS://Jobs.Example.COM/a/b?x=1#frag ") == "https://jobs.example.com/a/b?x=1"
    assert clean_https_url("https://jobs.example.com:443/a") == "https://jobs.example.com/a"
    assert clean_https_url("https://bücher.example.com/a") == "https://xn--bcher-kva.example.com/a"


def test_unwrap_google_redirect():
    wrapped = "https://www.google.com/url?rct=j&sa=t&url=https%3A%2F%2Fjobs.example.com%2Fa%3Fid%3D1&ct=ga&cd=abc"
    assert unwrap_google_redirect(wrapped) == "https://jobs.example.com/a?id=1"
    assert unwrap_google_redirect("https://jobs.example.com/a") == "https://jobs.example.com/a"
    # an unwrapped target that is not a safe https URL is refused, not passed along
    assert unwrap_google_redirect("https://www.google.com/url?url=javascript%3Aalert(1)") is None
    assert unwrap_google_redirect("https://www.google.com/url?url=http%3A%2F%2Fjobs.example.com") is None
    # other hosts' "url" parameters are not redirect wrappers
    assert unwrap_google_redirect("https://evil.example.net/url?url=https%3A%2F%2Fjobs.example.com") == (
        "https://evil.example.net/url?url=https%3A%2F%2Fjobs.example.com")


def test_build_posting_truncates_cleans_and_validates():
    posting = build_posting(origin="import", source_label="CSV import", title="  AI ​Engineer  ", company="Acme",
                            url="https://jobs.example.com/1", description="x" * 70000)
    assert posting.title == "AI Engineer" and len(posting.description_text) == 60000
    assert posting.origin == "import" and posting.source_id is None


def test_build_posting_strips_spreadsheet_formula_prefixes():
    posting = build_posting(origin="import", source_label="CSV import", title="=HYPERLINK(1)", company="@SUM(A1)",
                            url="https://jobs.example.com/1")
    assert posting.title == "HYPERLINK(1)" and posting.company == "SUM(A1)"


@pytest.mark.parametrize("kwargs", [
    {"title": "", "company": "A", "url": "https://jobs.example.com/1"},
    {"title": "T", "company": " ", "url": "https://jobs.example.com/1"},
    {"title": "T", "company": "A", "url": "http://jobs.example.com/1"},
])
def test_build_posting_rejects_bad_input_with_a_reason(kwargs):
    with pytest.raises(PostingError):
        build_posting(origin="import", source_label="x", **kwargs)


def test_client_id_is_stable_and_scoped_by_origin():
    a = client_id_for("alerts_rss", "https://jobs.example.com/1")
    assert a == client_id_for("alerts_rss", "https://jobs.example.com/1")
    assert a != client_id_for("gmail", "https://jobs.example.com/1")
    assert a.startswith("alerts_rss:") and len(a) <= 64


@pytest.mark.parametrize("host", [
    "0x7f.0.0.1", "0177.0.0.1", "127.0.0.01", "127.0.0.0x1", "127.1", "2130706433", "0x7f000001", "0X7F.0.0.1", "017700000001",
    "10.1", "192.168.1", "0x0a.0x00.0x00.0x01", "1.2.3.4", "0.0.0.0", "169.254.169.254", "example.0x", "a.b.123",
])
def test_numeric_spellings_of_ip_addresses_are_refused(host):
    assert clean_https_url(f"https://{host}/x") is None


@pytest.mark.parametrize("host", ["job1.example.com", "1password.com", "0x7f.example.com", "127.example.org", "a1.b2.c3.dev", "123.example.co.uk", "xn--bcher-kva.example"])
def test_hostnames_with_digits_still_pass(host):
    assert clean_https_url(f"https://{host}/x") == f"https://{host}/x"


def test_the_ingest_path_refuses_numeric_hosts(tmp_path):
    from jhp.integrations.postings import PostingError, build_posting

    with pytest.raises(PostingError):
        build_posting(origin="import", source_label="x", title="T", company="C", url="https://0x7f.0.0.1/x")
