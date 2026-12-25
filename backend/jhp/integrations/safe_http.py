"""SSRF-safe outbound HTTP for the worker (RSS feeds, Gmail, Apollo). Never imported by the api package.

Rules: https only on port 443, no userinfo; the host is resolved once and EVERY address must be public
(global unicast: no loopback, private, link-local, CGNAT, multicast, reserved, documentation or mapped-private
ranges); the request is then sent to the validated IP with the original Host header and TLS server name, so a
second DNS answer cannot redirect it (DNS rebinding); redirects are followed manually (max 3) and each hop is
validated again; the response body is streamed and aborted at `max_bytes`; only the host (never path or query)
is written to network_log.
"""
from __future__ import annotations

import ipaddress
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

from jhp.integrations.store import NetworkLog
from jhp.integrations.urls import clean_https_url

MAX_REDIRECTS = 3
DEFAULT_MAX_BYTES = 2 * 1024 * 1024
DEFAULT_TIMEOUT_S = 15.0
DEFAULT_DEADLINE_S = 30.0  # total time for one call including redirects and a slow-dripping body
USER_AGENT = "jhp-worker/0.1 (+local job-hunt app)"
_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})
_NEVER_SENT = frozenset({"bad_url", "dns", "blocked"})


class FetchError(Exception):
    """`code` is one of blocked, bad_url, dns, timeout, network, too_large, too_many_redirects."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class FetchResult:
    status: int
    body: bytes
    final_url: str
    headers: dict[str, str]

    def json(self):
        import json

        return json.loads(self.body.decode("utf-8"))


# NAT64 prefixes embed an IPv4 address (64:ff9b::7f00:1 would reach 127.0.0.1 on a NAT64 network).
_NAT64 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))


def assert_public_ip(address: str) -> None:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError as error:
        raise FetchError("blocked", "not an IP address") from error
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if not ip.is_global or ip.is_multicast:
        raise FetchError("blocked", "address is not public")
    if isinstance(ip, ipaddress.IPv6Address) and (ip.sixtofour is not None or ip.teredo is not None or any(ip in net for net in _NAT64)):
        raise FetchError("blocked", "tunnel or translation address")


def never_sent(error: FetchError) -> bool:
    """True when the request certainly did not reach the server (refused here, or no connection was ever made)."""
    return error.code in _NEVER_SENT or isinstance(error.__cause__, (httpx.ConnectError, httpx.ConnectTimeout))


def system_resolver(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(info[4][0] for info in infos))


class SafeFetcher:
    def __init__(
        self,
        resolver: Callable[[str], list[str]] = system_resolver,
        transport: httpx.BaseTransport | None = None,
        max_bytes: int = DEFAULT_MAX_BYTES,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        allowed_hosts: frozenset[str] | None = None,
        netlog: NetworkLog | None = None,
        purpose: str = "rss",
        deadline_s: float = DEFAULT_DEADLINE_S,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._deadline_s = deadline_s
        self._monotonic = monotonic
        self._resolve = resolver
        self._transport = transport
        self._max_bytes = max_bytes
        self._timeout = timeout_s
        self._allowed = allowed_hosts
        self._netlog = netlog
        self._purpose = purpose

    def get(self, url: str, headers: dict[str, str] | None = None) -> FetchResult:
        return self._request("GET", url, headers or {}, None, None)

    def post(self, url: str, headers: dict[str, str] | None = None, json: object | None = None,
             form: dict[str, str] | None = None) -> FetchResult:
        return self._request("POST", url, headers or {}, json, form)

    # ----------------------------------------------------------------- internals
    def _validated_target(self, url: str) -> tuple[str, str, str]:
        clean = clean_https_url(url)
        if clean is None:
            raise FetchError("bad_url", "not a public https URL")
        parts = urlsplit(clean)
        host = parts.hostname or ""
        if self._allowed is not None and host not in self._allowed:
            raise FetchError("blocked", "host is not allowed for this integration")
        try:
            addresses = self._resolve(host)
        except OSError as error:
            raise FetchError("dns", "name did not resolve") from error
        if not addresses:
            raise FetchError("dns", "name did not resolve")
        for address in addresses:
            assert_public_ip(address)
        ip = addresses[0]
        pinned = f"[{ip}]" if ":" in ip else ip
        path = parts.path + (f"?{parts.query}" if parts.query else "")
        return host, f"https://{pinned}{path}", clean

    def _log(self, host: str, status: str, size: int) -> None:
        if self._netlog is not None:
            self._netlog.add(self._purpose, host, status, size)

    def _request(self, method: str, url: str, headers: dict[str, str], json: object | None,
                 form: dict[str, str] | None) -> FetchResult:
        current = url
        started = self._monotonic()

        def check_deadline(host: str) -> None:
            if self._monotonic() - started > self._deadline_s:
                self._log(host, "timeout", 0)
                raise FetchError("timeout", "the call took too long overall")

        for _ in range(MAX_REDIRECTS + 1):
            host, pinned_url, clean = self._validated_target(current)
            check_deadline(host)
            request_headers = {"Host": host, "User-Agent": USER_AGENT, "Accept-Encoding": "identity", **headers}
            try:
                with httpx.Client(transport=self._transport, timeout=self._timeout, follow_redirects=False,
                                  trust_env=False) as client:
                    request = client.build_request(
                        method, pinned_url, headers=request_headers, json=json, data=form,
                        extensions={"sni_hostname": host})
                    response = client.send(request, stream=True)
                    try:
                        status = response.status_code
                        if status in _REDIRECT_CODES and response.headers.get("location"):
                            self._log(host, str(status), 0)
                            current = urljoin(clean, response.headers["location"])
                            method, json, form = "GET", None, None  # a redirect never replays a body or secrets
                            headers = {k: v for k, v in headers.items() if k.lower() == "accept"}
                            continue
                        body = bytearray()
                        for chunk in response.iter_bytes():
                            check_deadline(host)
                            body.extend(chunk)
                            if len(body) > self._max_bytes:
                                self._log(host, "too_large", len(body))
                                raise FetchError("too_large", "response body exceeds the size limit")
                        self._log(host, str(status), len(body))
                        return FetchResult(status, bytes(body), clean, {k.lower(): v for k, v in response.headers.items()})
                    finally:
                        response.close()
            except httpx.TimeoutException as error:
                self._log(host, "timeout", 0)
                raise FetchError("timeout", "request timed out") from error
            except httpx.HTTPError as error:
                self._log(host, "network", 0)
                raise FetchError("network", "network error") from error
        raise FetchError("too_many_redirects", "too many redirects")
