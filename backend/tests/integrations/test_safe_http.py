"""The worker-side HTTP client: https only, public IPs only (resolved once and pinned), capped, no blind redirects."""
from __future__ import annotations

import httpx
import pytest

from contracts import tables
from jhp.integrations.safe_http import FetchError, SafeFetcher, assert_public_ip
from jhp.integrations.store import NetworkLog

from .conftest import table_rows


def resolver(mapping):
    def resolve(host: str) -> list[str]:
        if host not in mapping:
            raise OSError("nxdomain")
        return mapping[host]
    return resolve


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.1.2.3", "192.168.0.9", "172.16.5.5", "169.254.169.254", "0.0.0.0",
                                "::1", "fe80::1", "fc00::1", "::ffff:127.0.0.1", "64:ff9b::7f00:1", "64:ff9b::a00:1", "64:ff9b:1::7f00:1", "100.64.0.1", "224.0.0.1", "192.0.2.1"])
def test_non_public_addresses_are_refused(ip):
    with pytest.raises(FetchError) as caught:
        assert_public_ip(ip)
    assert caught.value.code == "blocked"


def test_public_addresses_pass():
    assert_public_ip("93.184.216.34")
    assert_public_ip("2606:4700:4700::1111")


def make(mapping, handler, **kwargs):
    return SafeFetcher(resolver=resolver(mapping), transport=httpx.MockTransport(handler), **kwargs)


def test_request_is_pinned_to_the_validated_ip_with_host_and_sni():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"], seen["host"], seen["sni"] = str(request.url), request.headers["host"], request.extensions.get("sni_hostname")
        return httpx.Response(200, content=b"<feed/>")

    result = make({"feeds.example.com": ["93.184.216.34"]}, handler).get("https://feeds.example.com/a?b=1")
    assert result.status == 200 and result.body == b"<feed/>"
    assert seen == {"url": "https://93.184.216.34/a?b=1", "host": "feeds.example.com", "sni": "feeds.example.com"}


def test_dns_rebinding_to_a_private_address_is_refused_before_any_request():
    called = []

    def handler(request):
        called.append(request)
        return httpx.Response(200)

    fetcher = make({"evil.example.com": ["93.184.216.34", "10.0.0.5"]}, handler)
    with pytest.raises(FetchError) as caught:
        fetcher.get("https://evil.example.com/")
    assert caught.value.code == "blocked" and not called


@pytest.mark.parametrize("url", ["http://feeds.example.com/a", "https://127.0.0.1/a", "https://user:pw@feeds.example.com/",
                                 "https://feeds.example.com:8443/", "file:///etc/passwd", "https://[::1]/"])
def test_bad_urls_are_refused(url):
    with pytest.raises(FetchError) as caught:
        make({"feeds.example.com": ["93.184.216.34"]}, lambda r: httpx.Response(200)).get(url)
    assert caught.value.code in {"blocked", "bad_url"}


def test_redirects_are_followed_with_revalidation_and_capped():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers["host"] == "a.example.com":
            return httpx.Response(302, headers={"location": "https://b.example.com/final"})
        return httpx.Response(200, content=b"ok")

    mapping = {"a.example.com": ["93.184.216.34"], "b.example.com": ["93.184.216.35"]}
    result = make(mapping, handler).get("https://a.example.com/start")
    assert result.body == b"ok" and result.final_url == "https://b.example.com/final"

    def private(request):
        return httpx.Response(302, headers={"location": "https://intranet.example.com/"})

    with pytest.raises(FetchError) as caught:
        make({**mapping, "intranet.example.com": ["10.0.0.1"]}, private).get("https://a.example.com/start")
    assert caught.value.code == "blocked"

    def loop(request):
        return httpx.Response(302, headers={"location": "https://a.example.com/again"})

    with pytest.raises(FetchError) as caught:
        make(mapping, loop).get("https://a.example.com/start")
    assert caught.value.code == "too_many_redirects"


def test_redirect_to_http_or_other_scheme_is_refused():
    def handler(request):
        return httpx.Response(302, headers={"location": "http://a.example.com/x"})

    with pytest.raises(FetchError):
        make({"a.example.com": ["93.184.216.34"]}, handler).get("https://a.example.com/")


def test_body_cap_aborts_the_download():
    def handler(request):
        return httpx.Response(200, content=b"x" * 5000)

    with pytest.raises(FetchError) as caught:
        make({"a.example.com": ["93.184.216.34"]}, handler, max_bytes=1000).get("https://a.example.com/")
    assert caught.value.code == "too_large"


def test_allowed_hosts_restrict_the_target():
    fetcher = make({"oauth2.googleapis.com": ["93.184.216.34"], "x.example.com": ["93.184.216.35"]},
                   lambda r: httpx.Response(200), allowed_hosts=frozenset({"oauth2.googleapis.com"}))
    assert fetcher.get("https://oauth2.googleapis.com/token").status == 200
    with pytest.raises(FetchError) as caught:
        fetcher.get("https://x.example.com/")
    assert caught.value.code == "blocked"


def test_post_sends_form_and_json_and_logs_host_only(engine, clock):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"], seen["type"] = request.content, request.headers["content-type"]
        return httpx.Response(200, json={"ok": True})

    fetcher = make({"api.example.com": ["93.184.216.34"]}, handler, netlog=NetworkLog(engine, clock), purpose="apollo")
    result = fetcher.post("https://api.example.com/v1/x?secret=1", json={"a": 1}, headers={"x-api-key": "k"})
    assert result.status == 200 and seen["type"].startswith("application/json")
    fetcher.post("https://api.example.com/token", form={"code": "abc"})
    assert seen["body"] == b"code=abc"
    rows = table_rows(engine, tables.network_log)
    assert [r["host"] for r in rows] == ["api.example.com"] * 2 and all(r["purpose"] == "apollo" for r in rows)
    assert "secret" not in str(rows)


def test_network_errors_map_to_codes():
    def boom(request):
        raise httpx.ConnectTimeout("t")

    with pytest.raises(FetchError) as caught:
        make({"a.example.com": ["93.184.216.34"]}, boom).get("https://a.example.com/")
    assert caught.value.code == "timeout"
    with pytest.raises(FetchError) as caught:
        make({}, lambda r: httpx.Response(200)).get("https://nowhere.example.com/")
    assert caught.value.code == "dns"


def test_a_slow_dripping_body_hits_the_overall_deadline():
    now = [0.0]

    class Drip(httpx.SyncByteStream):
        def __iter__(self):
            for _ in range(1000):
                now[0] += 5.0  # five seconds per tiny chunk: each chunk is "in time" for a per-read timeout
                yield b"x"

    def handler(request):
        return httpx.Response(200, stream=Drip())

    fetcher = make({"a.example.com": ["93.184.216.34"]}, handler, deadline_s=30.0, monotonic=lambda: now[0])
    with pytest.raises(FetchError) as caught:
        fetcher.get("https://a.example.com/")
    assert caught.value.code == "timeout" and now[0] <= 40.0, "stopped right after the deadline, not after 1000 chunks"


def test_the_deadline_covers_redirect_hops_too():
    now = [0.0]

    def handler(request):
        now[0] += 20.0
        return httpx.Response(302, headers={"location": "https://a.example.com/next"})

    fetcher = make({"a.example.com": ["93.184.216.34"]}, handler, deadline_s=30.0, monotonic=lambda: now[0])
    with pytest.raises(FetchError) as caught:
        fetcher.get("https://a.example.com/")
    assert caught.value.code == "timeout"


def test_credentials_are_dropped_on_every_redirect():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({k.lower(): v for k, v in request.headers.items()})
        if len(seen) == 1:
            return httpx.Response(302, headers={"location": "https://b.example.com/final"})
        return httpx.Response(200, content=b"ok")

    mapping = {"a.example.com": ["93.184.216.34"], "b.example.com": ["93.184.216.35"]}
    make(mapping, handler).get("https://a.example.com/", headers={"Authorization": "Bearer secret-token", "x-api-key": "k", "Accept": "text/html"})
    assert seen[0]["authorization"] == "Bearer secret-token" and seen[0]["x-api-key"] == "k"
    assert "authorization" not in seen[1] and "x-api-key" not in seen[1] and seen[1]["accept"] == "text/html"


def test_the_client_never_reads_proxy_settings_or_follows_redirects_itself(monkeypatch):
    used = {}
    real = httpx.Client

    def spy(*args, **kwargs):
        used.update(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr("jhp.integrations.safe_http.httpx.Client", spy)
    make({"a.example.com": ["93.184.216.34"]}, lambda r: httpx.Response(200, content=b"ok")).get("https://a.example.com/")
    assert used["trust_env"] is False and used["follow_redirects"] is False
