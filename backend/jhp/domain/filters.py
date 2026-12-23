"""Deterministic posting filters: title, location (UAE-first, YC/HN remote-region rule), age, expiry, workplace,
salary, visa and cooldown. Code only, zero tokens; a failed filter records a reason and never deletes anything.

Derived in part from the upstream scanner project (c) Santiago Fernandez de Valderrama, MIT (scan.mjs buildLocationFilter,
buildPostingAgeFilter, buildVisaFilter, buildSalaryFilter, buildWorkplaceFilter, titleSignalsRemote and
buildCooldownFilter at f71ce045), re-expressed over contracts.models.Profile and NormalizedPosting.

Location policy:
* standard: the posting passes when its location text or country matches a target location (UAE aliases are
  added automatically when the user targets the UAE), when no target is set, or when the title says remote and
  remote_title_fallback is on. block_hard always rejects, always_allow always passes.
* remote_ok_if_region_allows (SourceConfig.location_policy for YC / Hacker News sources): a remote posting
  passes when it names no region restriction, or its remote_scope covers a target country (worldwide, EMEA,
  MENA, GCC, AE, ...). A remote role restricted to US/Canada/EU only is dropped. A non-remote posting follows
  the standard rule.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal

from contracts.models import NormalizedPosting, Profile

FilterReason = Literal[
    "skipped_title", "skipped_location", "skipped_location_region", "skipped_age", "skipped_expired",
    "skipped_workplace", "skipped_salary", "skipped_visa", "skipped_excluded_company", "skipped_cooldown",
]

UAE_ALIASES = (
    "united arab emirates", "uae", "dubai", "abu dhabi", "sharjah", "ajman", "ras al khaimah", "fujairah",
    "umm al quwain", "al ain", "difc", "masdar", "ae",
)
# Where a target country can be reached from a remote role restricted to these scopes.
COUNTRY_REGIONS: dict[str, frozenset[str]] = {
    "AE": frozenset({"AE", "GCC", "MENA", "EMEA", "worldwide"}),
    "SA": frozenset({"SA", "GCC", "MENA", "EMEA", "worldwide"}),
    "QA": frozenset({"QA", "GCC", "MENA", "EMEA", "worldwide"}),
    "GB": frozenset({"GB", "EU", "EMEA", "worldwide"}),
    "DE": frozenset({"DE", "EU", "EMEA", "worldwide"}),
    "NL": frozenset({"NL", "EU", "EMEA", "worldwide"}),
    "IE": frozenset({"IE", "EU", "EMEA", "worldwide"}),
    "US": frozenset({"US", "AMERICAS", "worldwide"}),
    "CA": frozenset({"CA", "AMERICAS", "worldwide"}),
    "IN": frozenset({"IN", "APAC", "worldwide"}),
    "SG": frozenset({"SG", "APAC", "worldwide"}),
}
UAE_COUNTRY = "AE"
WORLDWIDE_LABELS = frozenset({"worldwide", "anywhere in the world", "remote (worldwide)"})

REMOTE_TITLE_RE = re.compile(r"(?<![a-z])remote(?=$|\s*[^a-z\s]|\s+in\b)")
REMOTE_NEGATED_RE = re.compile(r"\b(?:non|not|no)[^a-z]*remote")

DEFAULT_VISA_POSITIVE = (
    "visa sponsorship", "sponsor a visa", "sponsor visas", "will sponsor", "sponsorship available",
    "sponsorship is available", "eligible for sponsorship", "provide sponsorship", "offer sponsorship",
    "immigration support", "relocation support", "relocation package", "relocation assistance", "h-1b", "h1b",
    "employment pass", "golden visa", "employment visa", "work permit sponsorship", "eu blue card", "blue card",
    "skilled worker visa",
)
DEFAULT_VISA_NEGATIVE = (
    "no visa sponsorship", "no sponsorship", "without sponsorship", "unable to sponsor", "not able to sponsor",
    "cannot sponsor", "do not sponsor", "does not sponsor", "not offer sponsorship", "not provide sponsorship",
    "sponsorship is not available", "sponsorship not available", "not offer visa sponsorship",
    "citizens and permanent residents only", "permanent residents only", "must be a citizen",
    "must already have the right to work", "must have the right to work",
)
RELOCATION_POSITIVE = ("relocation support", "relocation package", "relocation assistance", "relocation provided")
RELOCATION_REQUIRED = ("must relocate", "relocation required", "willing to relocate", "relocate to")


def _fold(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text or "")).strip().lower()


def _compile_keyword(keyword: str) -> re.Pattern[str]:
    word = _fold(keyword)
    return re.compile(rf"(?<![\w]){re.escape(word)}(?![\w])")


def _matches_any(patterns: Sequence[re.Pattern[str]], text: str) -> bool:
    return any(p.search(text) for p in patterns)


def title_signals_remote(title: str | None) -> bool:
    lower = (title or "").lower()
    return bool(lower.strip()) and not REMOTE_NEGATED_RE.search(lower) and bool(REMOTE_TITLE_RE.search(lower))


@dataclass(frozen=True)
class FilterConfig:
    title_positive: tuple[str, ...] = ()
    title_negative: tuple[str, ...] = ()
    location_allow: tuple[str, ...] = ()
    location_always_allow: tuple[str, ...] = ()
    location_block: tuple[str, ...] = ()
    location_block_hard: tuple[str, ...] = ()
    target_countries: frozenset[str] = frozenset()
    strict_location: bool = False
    remote_title_fallback: bool = True
    workplace_allow: frozenset[str] = frozenset()
    include_unknown_workplace: bool = True
    max_age_days: int | None = None
    needs_visa_sponsorship: bool = False
    visa_negative: tuple[str, ...] = DEFAULT_VISA_NEGATIVE
    salary_min: float = 0
    salary_max: float = 0
    salary_currency: str = ""
    excluded_companies: frozenset[str] = frozenset()
    cooldowns: Mapping[str, date] = field(default_factory=dict)  # company_key -> do not re-apply before
    problems: tuple[str, ...] = ()  # profile entries that were rejected (reported, never silently dropped)


def _uae_targeted(locations: Sequence[str]) -> bool:
    folded = {_fold(x) for x in locations}
    return any(x in UAE_ALIASES for x in folded) or any(re.search(r"\b(uae|dubai|abu dhabi|emirates)\b", x) for x in folded)


def _hard_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _company_key(name: str) -> str:
    from jhp.domain.normalize import company_key
    return company_key(name)


def _cooldowns(raw: object) -> tuple[dict[str, date], tuple[str, ...]]:
    """hard_filters["cooldowns"] = ["Company name: YYYY-MM-DD", ...] (do not re-apply before).
    Returns the valid entries and a problem note for each rejected one (never the entry text itself)."""
    out: dict[str, date] = {}
    problems: list[str] = []
    entries = raw if isinstance(raw, list) else []
    if raw is not None and not isinstance(raw, list):
        problems.append("cooldowns must be a list")
    for number, entry in enumerate(entries, start=1):
        name, _, until = str(entry).rpartition(":")
        key = _company_key(name.strip())
        try:
            out[key] = date.fromisoformat(until.strip())
        except ValueError:
            problems.append(f"cooldown entry {number}: not 'Company: YYYY-MM-DD'")
            out.pop(key, None)
            continue
        if not key:
            problems.append(f"cooldown entry {number}: empty company name")
            del out[key]
    return out, tuple(problems)


def config_from_profile(profile: Profile) -> FilterConfig:
    """Build the filter configuration from the user's profile (WP8 owns the profile; this only reads it)."""
    targets = tuple(profile.target_locations)
    hard = profile.hard_filters
    allow = list(targets)
    countries = {t.upper() for t in targets if re.fullmatch(r"[A-Za-z]{2}", t)}
    always: list[str] = []
    if _uae_targeted(targets):
        allow += [a for a in UAE_ALIASES if a not in {_fold(t) for t in allow}]
        countries.add(UAE_COUNTRY)
        always += ["united arab emirates", "uae", "dubai", "abu dhabi"]
    salary = profile.salary_expectation
    needs_visa = bool(hard.get("needs_visa_sponsorship")) or bool(profile.visa and re.search(
        r"\b(need|require|requires|sponsor|sponsorship)\b", profile.visa, re.I))
    cooldowns, problems = _cooldowns(hard.get("cooldowns"))
    block = hard.get("block_locations", [])
    return FilterConfig(
        title_positive=tuple(dict.fromkeys([*profile.target_titles, *profile.include_keywords])),
        title_negative=tuple(profile.exclude_keywords),
        location_allow=tuple(allow),
        location_always_allow=tuple(always),
        location_block=tuple(block) if isinstance(block, list) else (),
        target_countries=frozenset(countries),
        strict_location=bool(hard.get("strict_location", False)),
        workplace_allow=frozenset(profile.work_modes),
        max_age_days=_hard_int(hard.get("max_age_days")),
        needs_visa_sponsorship=needs_visa,
        salary_min=float(salary.min or 0) if salary else 0,
        salary_max=float(salary.max or 0) if salary else 0,
        salary_currency=salary.currency if salary else "",
        excluded_companies=frozenset(x for c in profile.excluded_companies for x in (_fold(c), _company_key(c)) if x),
        cooldowns=cooldowns,
        problems=problems,
    )


@dataclass(frozen=True)
class FilterResult:
    passed: bool
    reasons: tuple[str, ...] = ()
    visa_signal: Literal["positive", "negative", "none"] = "none"
    relocation_signal: Literal["offered", "required", "none"] = "none"


def sponsorship_signal(text: str, config: FilterConfig | None = None) -> Literal["positive", "negative", "none"]:
    """Sponsorship wording in the posting. Negative wins: 'no visa sponsorship' contains 'visa sponsorship'."""
    lower = _fold(text)
    negative = config.visa_negative if config else DEFAULT_VISA_NEGATIVE
    if any(k in lower for k in negative):
        return "negative"
    if any(k in lower for k in DEFAULT_VISA_POSITIVE):
        return "positive"
    return "none"


def relocation_signal(text: str) -> Literal["offered", "required", "none"]:
    lower = _fold(text)
    if any(k in lower for k in RELOCATION_POSITIVE):
        return "offered"
    if any(k in lower for k in RELOCATION_REQUIRED):
        return "required"
    return "none"


def _title_ok(title: str, config: FilterConfig) -> bool:
    lower = _fold(title)
    if config.title_negative and _matches_any([_compile_keyword(k) for k in config.title_negative if k.strip()], lower):
        return False
    positives = [_compile_keyword(k) for k in config.title_positive if k.strip()]
    return not positives or _matches_any(positives, lower)


def _is_remote(p: NormalizedPosting) -> bool:
    return p.workplace == "remote" or title_signals_remote(p.title)


def covered_regions(config: FilterConfig) -> frozenset[str]:
    out: set[str] = {"worldwide"}
    for country in config.target_countries:
        out |= COUNTRY_REGIONS.get(country, frozenset({country}))
    return frozenset(out)


def _standard_location_ok(p: NormalizedPosting, config: FilterConfig) -> bool:
    location = _fold(p.location or "")
    country = (p.country or "").upper()
    texts = [location]
    if not location and not country:
        return not config.strict_location
    def hit(keywords: Sequence[str]) -> bool:
        patterns = [_compile_keyword(k) for k in keywords if k.strip()]
        return _matches_any(patterns, location) or (
            country != "" and country in {k.upper() for k in keywords if len(k) == 2}
        ) or any(p_.search(t) for p_ in patterns for t in texts[1:])
    if config.location_block_hard and hit(config.location_block_hard):
        return False
    if config.location_always_allow and hit(config.location_always_allow):
        return True
    if config.location_block and hit(config.location_block):
        return False
    if not config.location_allow:
        return True
    if hit(config.location_allow) or (country and country in config.target_countries):
        return True
    if not config.strict_location and location in WORLDWIDE_LABELS:
        return True
    return config.remote_title_fallback and title_signals_remote(p.title)


def location_decision(p: NormalizedPosting, config: FilterConfig,
                      policy: Literal["standard", "remote_ok_if_region_allows"]) -> str | None:
    """None when the posting passes, else the reason code."""
    blocked_hard = config.location_block_hard and any(
        _compile_keyword(k).search(_fold(p.location or "")) for k in config.location_block_hard if k.strip())
    if blocked_hard:
        return "skipped_location"
    if policy == "remote_ok_if_region_allows" and _is_remote(p):
        if p.remote_scope is None:
            return None  # remote with no stated restriction
        if not config.target_countries and not config.location_allow:
            return None  # the user set no location target: nothing to exclude
        return None if covered_regions(config) & set(p.remote_scope) else "skipped_location_region"
    return None if _standard_location_ok(p, config) else "skipped_location"


def _age_ok(p: NormalizedPosting, config: FilterConfig, now: datetime) -> bool:
    if not config.max_age_days or p.posted_at is None:
        return True
    posted = p.posted_at if p.posted_at.tzinfo else p.posted_at.replace(tzinfo=timezone.utc)
    return posted >= now - timedelta(days=config.max_age_days)


def _salary_ok(p: NormalizedPosting, config: FilterConfig) -> bool:
    if p.salary is None or (config.salary_min == 0 and config.salary_max == 0):
        return True
    low = p.salary.min if p.salary.min is not None else p.salary.max
    high = p.salary.max if p.salary.max is not None else p.salary.min
    if low is None and high is None:
        return True
    if config.salary_currency and p.salary.currency and p.salary.currency != config.salary_currency:
        return True  # a different currency cannot be compared; do not drop on a guess
    if config.salary_min > 0 and high is not None and high < config.salary_min:
        return False
    return not (config.salary_max > 0 and low is not None and low > config.salary_max)


def _workplace_ok(p: NormalizedPosting, config: FilterConfig) -> bool:
    if not config.workplace_allow:
        return True
    if p.workplace is None:
        return config.include_unknown_workplace
    return p.workplace in config.workplace_allow


def apply_filters(p: NormalizedPosting, config: FilterConfig, *, company_key: str = "", now: datetime | None = None,
                  policy: Literal["standard", "remote_ok_if_region_allows"] = "standard",
                  description: str | None = None) -> FilterResult:
    """Run every filter; all failures are reported, not just the first.

    `description` is the guard-cleaned text (jhp.security.gate): signals are read from it, so a posting that only
    has HTML is judged on its visible text, never on hidden markup. It defaults to the posting's own text."""
    text = p.description_text if description is None else description
    now = now or datetime.now(timezone.utc)
    reasons: list[str] = []
    if not _title_ok(p.title, config):
        reasons.append("skipped_title")
    loc = location_decision(p, config, policy)
    if loc:
        reasons.append(loc)
    if not _age_ok(p, config, now):
        reasons.append("skipped_age")
    if p.closes_at is not None:
        closes = p.closes_at if p.closes_at.tzinfo else p.closes_at.replace(tzinfo=timezone.utc)
        if closes < now:
            reasons.append("skipped_expired")
    if not _workplace_ok(p, config):
        reasons.append("skipped_workplace")
    if not _salary_ok(p, config):
        reasons.append("skipped_salary")
    visa = sponsorship_signal(text, config)
    if config.needs_visa_sponsorship and visa == "negative":
        reasons.append("skipped_visa")
    if _fold(p.company) in config.excluded_companies or (company_key and company_key in config.excluded_companies):
        reasons.append("skipped_excluded_company")
    until = config.cooldowns.get(company_key)
    if until is not None and now.date() < until:
        reasons.append("skipped_cooldown")
    return FilterResult(not reasons, tuple(reasons), visa, relocation_signal(text))
