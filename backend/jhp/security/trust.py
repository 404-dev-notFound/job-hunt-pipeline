"""Lightweight trust heuristics for a scraped posting: apply-link host checks, never a drop, only flags.

Derived from the upstream scanner project (c) Santiago Fernandez de Valderrama, MIT (providers/_trust-validator.mjs at f71ce045).
Python port; the score is 0..1 here (the Node original used 0..100).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import urlsplit

SUSPICIOUS_DOMAINS = (
    "bit.ly", "tinyurl.com", "t.co", "forms.gle", "goo.gl", "shorturl.at", "rebrand.ly", "cutt.ly",
)
ATS_ALLOWLIST = (
    "greenhouse.io", "ashbyhq.com", "lever.co", "workday.com", "smartrecruiters.com", "jobvite.com",
    "myworkdayjobs.com", "recruitee.com", "workable.com", "icims.com", "taleo.net", "applytojob.com", "breezy.hr",
    "jazz.co", "bamboohr.com", "teamtailor.com", "paylocity.com", "careers.hibob.com", "join.com", "hirehive.com",
    "recruitmentplatform.com", "taleez.com", "oraclecloud.com", "successfactors.com", "successfactors.eu",
)
PENALTIES = {"invalid_url": 50, "missing_apply_url": 40, "suspicious_domain": 25, "company_domain_mismatch": 15}
MIN_WORD = 3

_NON_ALNUM_SPACE = re.compile(r"[^a-z0-9 ]")


@dataclass(frozen=True)
class TrustResult:
    score: float  # 0..1
    flags: tuple[str, ...]


def matches_domain_list(hostname: str, domains: tuple[str, ...]) -> bool:
    return any(hostname == d or hostname.endswith("." + d) for d in domains)


def _ascii_fold(company: str) -> str:
    # Punctuation is deleted, not turned into a separator: "Smith&Jones" must not become two words.
    folded = unicodedata.normalize("NFKD", company).encode("ascii", "ignore").decode("ascii").lower()
    return _NON_ALNUM_SPACE.sub("", folded).strip()


def company_matches_hostname(company: str, hostname: str) -> bool:
    """True when the company name plausibly appears in the host (or when nothing Latin is left to compare)."""
    if not company or not hostname:
        return True
    normalized = _ascii_fold(company)
    if not normalized:
        return True  # a non-Latin name can never appear in an ASCII host: absence proves nothing
    if normalized.replace(" ", "") in hostname:
        return True
    return any(w in hostname for w in normalized.split() if len(w) >= MIN_WORD)


def _host(url: str) -> str | None:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    return parts.hostname.lower()


def evaluate_trust(url: str | None, company: str | None) -> TrustResult:
    """Score the apply link: `url` is the link the user would follow, `company` the posting's employer."""
    flags: list[str] = []
    score = 100
    if not url or not url.strip():
        return TrustResult((100 - PENALTIES["missing_apply_url"]) / 100, ("missing_apply_url",))
    host = _host(url.strip())
    if host is None:
        return TrustResult((100 - PENALTIES["invalid_url"]) / 100, ("invalid_url",))
    if matches_domain_list(host, SUSPICIOUS_DOMAINS):
        flags.append("suspicious_domain")
        score -= PENALTIES["suspicious_domain"]
    if company and not matches_domain_list(host, ATS_ALLOWLIST) and not company_matches_hostname(company, host):
        flags.append("company_domain_mismatch")
        score -= PENALTIES["company_domain_mismatch"]
    return TrustResult(max(0, score) / 100, tuple(flags))
