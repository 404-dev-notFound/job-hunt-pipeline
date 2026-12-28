"""Validation for the user-selected Chat Completions endpoint."""
from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit, urlunsplit


def is_local_api_host(host: str) -> bool:
    if host in {"localhost", "host.docker.internal"}:
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    private_networks = tuple(ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))
    return address.is_loopback or any(address in network for network in private_networks)


def normalize_api_base(value: str) -> str:
    value = value.strip()
    if len(value) > 1024 or any(ord(c) <= 32 or ord(c) >= 127 or c in "\\?#" for c in value):
        raise ValueError("use a plain API base URL without credentials, query or fragment")
    try:
        parts = urlsplit(value)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise ValueError("invalid API base URL") from None
    if not host or parts.username is not None or parts.password is not None or "%" in parts.netloc:
        raise ValueError("enter an API base URL without credentials")
    if parts.scheme != "https" and not (parts.scheme == "http" and is_local_api_host(host)):
        raise ValueError("use HTTPS for remote providers; HTTP is available for local servers")
    if not all(c.isalnum() or c in ".-:" for c in host):
        raise ValueError("invalid API hostname")
    authority = f"[{host}]" if ":" in host else host
    if port is not None and port != {"http": 80, "https": 443}[parts.scheme]:
        authority += f":{port}"
    path = parts.path.rstrip("/")
    if path.endswith("/chat/completions"):
        raise ValueError("enter the base URL, ending before /chat/completions")
    return urlunsplit((parts.scheme, authority, path, "", ""))


def api_origin(base_url: str) -> str:
    parts = urlsplit(base_url)
    return f"{parts.scheme}://{parts.netloc}"


def bind_api_key(key: str, base_url: str) -> str:
    return f"{api_origin(base_url)}\n{key}"
