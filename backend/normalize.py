"""Normalisation helpers that turn messy job data into stable comparison keys."""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from urllib.parse import parse_qsl, urlencode, urlparse

LEGAL_SUFFIXES = frozenset(
    {
        "inc", "llc", "ltd", "limited", "fz", "fzllc", "fze", "fzco", "gmbh", "plc",
        "corp", "corporation", "co", "dmcc", "technologies", "llp", "sa", "ag", "bv",
        "pte", "pvt",
    }
)
ROLE_TOKEN_MAP = {
    "sr": "senior",
    "snr": "senior",
    "jr": "junior",
    "eng": "engineer",
    "engr": "engineer",
    "ml": "machine learning",
    "mle": "machine learning engineer",
    "dev": "developer",
}
LOCATION_NOISE = ("remote", "hybrid", "onsite", "on-site", "dubai", "abu dhabi", "uae")
TRACKING_PARAMS = frozenset(
    {"ref", "trk", "refid", "trackingid", "gh_src", "lever-source", "source", "src", "from"}
)
KNOWN_CITIES = (
    "abu dhabi", "dubai", "sharjah", "ajman", "ras al khaimah", "al ain", "remote",
    "riyadh", "doha", "london", "berlin", "amsterdam", "paris", "madrid", "barcelona",
    "dublin", "munich", "zurich", "lisbon", "stockholm", "copenhagen", "singapore",
)


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", text) if t]


def company_key(name: str) -> str:
    tokens = _tokens(_fold(name))
    while len(tokens) > 1 and tokens[-1] in LEGAL_SUFFIXES:
        tokens = tokens[:-1]
    return " ".join(tokens)


def role_key(title: str) -> str:
    text = _fold(title)
    text = text.replace("ai/ml", "ai ml")
    text = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", text)
    text = text.split(" | ")[0]
    noise = "|".join(re.escape(n) for n in LOCATION_NOISE)
    text = re.sub(rf"\s[-–—]\s*({noise})\b.*$", " ", text)
    mapped: list[str] = []
    for token in _tokens(text):
        mapped.extend(ROLE_TOKEN_MAP.get(token, token).split())
    return " ".join(sorted(mapped))


def title_similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, role_key(a), role_key(b)).ratio()


def city_key(location: str) -> str:
    text = _fold(location)
    if not text.strip():
        return ""
    hits = [(text.find(city), city) for city in KNOWN_CITIES if city in text]
    if hits:
        return min(hits)[1]
    first = re.split(r"[,\-–(/|]", text)[0].strip()
    return " ".join(_tokens(first))


def _ats_key(host: str, parts: list[str]) -> str | None:
    if "greenhouse.io" in host and len(parts) >= 3 and parts[1] == "jobs":
        return f"greenhouse:{parts[0].lower()}:{parts[2]}"
    if host == "jobs.lever.co" and len(parts) >= 2:
        return f"lever:{parts[0].lower()}:{parts[1].lower()}"
    if host == "jobs.ashbyhq.com" and len(parts) >= 2:
        return f"ashby:{parts[0].lower()}:{parts[1].lower()}"
    return None


def url_key(url: str) -> str:
    if not url or not url.strip():
        return ""
    parsed = urlparse(url.strip() if "://" in url else f"https://{url.strip()}")
    host = (parsed.hostname or "").lower().rstrip(".")
    host = host[4:] if host.startswith("www.") else host
    query = dict(parse_qsl(parsed.query))
    parts = [p for p in parsed.path.split("/") if p]

    if host.endswith("linkedin.com"):
        if query.get("currentJobId", "").isdigit():
            return f"linkedin:{query['currentJobId']}"
        match = re.search(r"/jobs/view/(?:[^/]*-)?(\d+)", parsed.path)
        if match:
            return f"linkedin:{match.group(1)}"
    if "indeed." in host:
        job_id = query.get("jk") or query.get("vjk")
        if job_id:
            return f"indeed:{job_id.lower()}"
    ats = _ats_key(host, parts)
    if ats:
        return ats

    kept = sorted(
        (k, v)
        for k, v in query.items()
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
    )
    path = "/" + "/".join(parts) if parts else ""
    suffix = f"?{urlencode(kept)}" if kept else ""
    return f"{host}{path}{suffix}"
