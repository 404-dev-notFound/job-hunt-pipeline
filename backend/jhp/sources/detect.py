"""ATS detection from a user-pasted careers URL.

Offline and pure: the URL is parsed, never fetched. A board is recognised only by its HOST (exact or
a documented subdomain shape, never a substring) and a validated slug, so a spoofed host or a slug
with path tricks is never claimed. `run_detect_source` then asks the scanner (which owns the
egress, the SSRF guard and robots.txt) to read one page of the detected board and reports what it
found; nothing is saved here: the UI confirms via POST /api/sources/custom.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlsplit

from contracts.api_models import AddSourceUrl
from contracts.models import ScanRequest, ScanSource, ScannerJobLine, SourceResultLine
from pydantic import ValidationError

SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
SUB = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
ORACLE_HOST = re.compile(r"^[a-z0-9-]+\.fa\.(?:[a-z0-9-]+\.)?(?:ocs\.)?oraclecloud(?:[1-9][0-9]?)?\.com$")
WORKDAY_HOST = re.compile(r"^([a-z0-9-]+)\.(wd[a-z0-9-]*)\.myworkdayjobs\.com$")
SUCCESSFACTORS_HOST = re.compile(r"^[a-z0-9.-]+\.(?:successfactors\.(?:com|eu)|jobs2web\.com)$")
LOCALE = re.compile(r"^[a-z]{2}-[A-Z]{2}$")
MAX_SAMPLE_TITLES = 3
MAX_TITLE_CHARS = 120
VERIFY_BUDGET_S = 60

_SLUG_HOSTS: dict[str, str] = {
    "job-boards.greenhouse.io": "greenhouse",
    "job-boards.eu.greenhouse.io": "greenhouse",
    "boards.greenhouse.io": "greenhouse",
    "boards.eu.greenhouse.io": "greenhouse",
    "jobs.lever.co": "lever",
    "jobs.eu.lever.co": "lever",
    "jobs.ashbyhq.com": "ashby",
    "apply.workable.com": "workable",
    "jobs.smartrecruiters.com": "smartrecruiters",
    "careers.smartrecruiters.com": "smartrecruiters",
}
_SUBDOMAIN_SUFFIXES: dict[str, str] = {
    ".recruitee.com": "recruitee",
    ".teamtailor.com": "teamtailor",
    ".pinpointhq.com": "pinpoint",
}


@dataclass(frozen=True)
class Detection:
    provider: str
    kind: str
    entry: dict[str, str]
    name: str


class ScannerLike(Protocol):
    def scan(self, req: ScanRequest) -> Any: ...


def _title(slug: str) -> str:
    words = re.sub(r"[-_.]+", " ", slug).split()
    return " ".join(w if any(c.isupper() for c in w[1:]) else w.capitalize() for w in words)[:200]


def detect_from_url(url: str) -> Detection | None:
    """Recognise a careers/board URL of a supported ATS; None for anything else."""
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or parts.username or parts.password or port not in (None, 443):
        return None
    host = (parts.hostname or "").lower().rstrip(".")
    if not host or "." not in host:
        return None
    segments = [s for s in parts.path.split("/") if s]

    if host in _SLUG_HOSTS:
        slug = segments[0] if segments else ""
        if not SLUG.fullmatch(slug) or slug in {"embed", "."}:
            return None
        return Detection(_SLUG_HOSTS[host], "ats_api", {"slug": slug}, _title(slug))

    for suffix, provider in _SUBDOMAIN_SUFFIXES.items():
        if host.endswith(suffix):
            label = host[: -len(suffix)]
            if SUB.fullmatch(label):
                return Detection(provider, "ats_api", {"slug": label}, _title(label))
            return None

    workday = WORKDAY_HOST.fullmatch(host)
    if workday:
        site_parts = segments[1:] if segments and LOCALE.fullmatch(segments[0]) else segments
        if not site_parts or not SLUG.fullmatch(site_parts[0]) or site_parts[0] in {"wday", "job"}:
            return None
        locale = f"{segments[0]}/" if segments and LOCALE.fullmatch(segments[0]) else ""
        return Detection("workday", "ats_api", {"careers_url": f"https://{host}/{locale}{site_parts[0]}"}, _title(workday.group(1)))

    if ORACLE_HOST.fullmatch(host):
        if "sites" not in segments or segments.index("sites") + 1 >= len(segments):
            return None
        idx = segments.index("sites")
        site = segments[idx + 1]
        if not SLUG.fullmatch(site):
            return None
        base = "/".join(segments[: idx + 2])
        return Detection("oraclecloud", "ats_api", {"careers_url": f"https://{host}/{base}"}, _title(host.split(".")[0]))

    if SUCCESSFACTORS_HOST.fullmatch(host):
        return Detection("successfactors", "ats_api", {"careers_url": f"https://{host}/"}, _title(host.split(".")[0] if host.split(".")[0] not in {"careers", "jobs"} else host.split(".")[1]))
    return None


def _verify(scanner: ScannerLike, detection: Detection) -> dict[str, Any]:
    request = ScanRequest(
        scan_id=uuid.uuid4(),
        budget_s=VERIFY_BUDGET_S,
        since_days=60,
        sources=[ScanSource(source_id=0, provider=detection.provider, entry={**detection.entry, "name": detection.name}, max_pages=1)],
    )
    status, count, http_status = "network", 0, None
    titles: list[str] = []
    try:
        for line in scanner.scan(request):
            if isinstance(line, ScannerJobLine) and len(titles) < MAX_SAMPLE_TITLES:
                titles.append(line.job.title[:MAX_TITLE_CHARS])
            elif isinstance(line, SourceResultLine):
                status, count, http_status = line.status, line.count, line.http_status
    except Exception:  # the scanner or the network failed: keep the detection, report it unverified
        status, count, http_status, titles = "network", 0, None, []
    return {"status": status, "count": count, "http_status": http_status, "sample_titles": titles}


def run_detect_source(payload: dict[str, Any], scanner: ScannerLike) -> dict[str, Any]:
    """Result stored on the task: the proposed source (provider + entry) and how a first read went."""
    try:
        body = AddSourceUrl.model_validate(payload)
    except ValidationError as err:
        raise ValueError("invalid detect_source payload") from err
    detection = detect_from_url(body.url)
    if detection is None:
        return {"detected": False, "reason": "unrecognized_careers_url"}
    name = (body.name or "").strip()[:200] or detection.name
    entry = {**detection.entry, "name": name}
    return {
        "detected": True,
        "provider": detection.provider,
        "kind": detection.kind,
        "name": name,
        "entry": entry,
        "location_policy": "standard",
        "verification": _verify(scanner, Detection(detection.provider, detection.kind, detection.entry, name)),
    }
