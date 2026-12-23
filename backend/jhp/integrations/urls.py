"""URL hygiene for links that arrive from mail, feeds, CSV files and pastes.

These URLs are stored as data and later opened by the user or fetched by the scanner (which has the SSRF guard).
Here we only accept absolute https URLs on public-looking DNS names, so a poisoned feed cannot plant
`javascript:`, credentials in the URL, IP literals or intranet names.
"""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import parse_qs, urlsplit, urlunsplit

MAX_URL_CHARS = 2048
_BAD_CHARS = re.compile(r"[\s\x00-\x1f\x7f<>\"'`\\^{}|]")
# A real top-level domain is never all digits or "0x..." hex: browsers and Node read "127.1", "0x7f.0.0.1",
# "0177.0.0.1", "127.0.0.01", "2130706433" and "127.0.0.0x1" as IPv4 addresses, so a host whose LAST label looks like a
# number is an address in disguise and is refused.
_NUMERIC_LABEL = re.compile(r"^(?:0x[0-9a-f]*|[0-9]+)$", re.I)
_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
GOOGLE_REDIRECT_HOSTS = frozenset({"www.google.com", "google.com"})


def _valid_host(host: str) -> str | None:
    if not host or len(host) > 253:
        return None
    try:
        ipaddress.ip_address(host.strip("[]"))
        return None  # IP literals are never accepted
    except ValueError:
        pass
    try:
        ascii_host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return None
    labels = ascii_host.split(".")
    if len(labels) < 2 or ascii_host in {"localhost"} or ascii_host.endswith((".local", ".localhost", ".internal")):
        return None
    if not all(_LABEL.match(label) for label in labels) or _NUMERIC_LABEL.match(labels[-1]):
        return None
    return ascii_host


def clean_https_url(raw: str | None) -> str | None:
    """The canonical https URL (no fragment, default port dropped, IDN as punycode) or None if unacceptable."""
    if not raw:
        return None
    candidate = raw.strip()
    if not candidate or len(candidate) > MAX_URL_CHARS or _BAD_CHARS.search(candidate):
        return None
    try:
        parts = urlsplit(candidate)
        port = parts.port
        hostname = parts.hostname
    except ValueError:
        return None
    if parts.scheme.lower() != "https" or parts.username is not None or parts.password is not None:
        return None
    if port not in (None, 443):
        return None
    host = _valid_host(hostname or "")
    if host is None:
        return None
    result = urlunsplit(("https", host, parts.path or "/", parts.query, ""))
    return result if len(result) <= MAX_URL_CHARS else None


def unwrap_google_redirect(url: str) -> str | None:
    """Google Alerts links are `https://www.google.com/url?...&url=<target>`: return the clean target.

    URLs on other hosts are returned unchanged (cleaned); a wrapper whose target is not a clean https URL
    yields None.
    """
    cleaned = clean_https_url(url)
    if cleaned is None:
        return None
    parts = urlsplit(cleaned)
    if parts.hostname not in GOOGLE_REDIRECT_HOSTS or parts.path != "/url":
        return cleaned
    target = parse_qs(parts.query).get("url") or parse_qs(parts.query).get("q")
    return clean_https_url(target[0]) if target else None
