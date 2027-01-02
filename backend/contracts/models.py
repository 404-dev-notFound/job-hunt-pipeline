"""Shared pydantic v2 models: contract A3 plus the wire formats of A5 (scanner), A6 (ingest) and A7 (render spool).

Every model is frozen and forbids unknown fields. Field limits here are the
limits everywhere: other packages validate against these models (Python) or the
JSON schemas generated from them (Node/TS, see contracts/jsonschemas.py).
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, time, timezone
from enum import StrEnum
from typing import Annotated, Any, Literal, Union
from uuid import UUID

from contracts.compatible import normalize_api_base

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    TypeAdapter,
    model_validator,
)


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --------------------------------------------------------------------------- job status (verbatim from backend/store.py)

JobStatus = Literal[
    "Needs scoring", "Below threshold", "Queued", "Ready to review", "Applied", "Skipped", "Interview", "Rejected", "Offer"
]
JOB_STATUSES: tuple[str, ...] = (
    "Needs scoring", "Below threshold", "Queued", "Ready to review", "Applied", "Skipped", "Interview", "Rejected", "Offer"
)
USER_OWNED: frozenset[str] = frozenset({"Applied", "Skipped", "Interview", "Rejected", "Offer"})
RESCORABLE: frozenset[str] = frozenset({"Needs scoring", "Below threshold", "Queued"})
APPLY_THRESHOLD = 4.0
FUZZY_TITLE_MIN = 0.9
MAX_CONTACTS = 2


class Tier(StrEnum):
    TRIAGE = "triage"
    SCORE = "score"
    TAILOR = "tailor"


class TaskKind(StrEnum):
    RUN_NOW = "run_now"
    TEST_AI_KEY = "test_ai_key"
    TEST_APOLLO = "test_apollo"
    GMAIL_EXCHANGE = "gmail_exchange"
    GMAIL_REVOKE = "gmail_revoke"
    PARSE_CV = "parse_cv"
    PROPOSE_TEMPLATE = "propose_template"
    DRY_RUN = "dry_run"
    FETCH_URL = "fetch_url"
    EXPORT = "export"
    DELETE_EVERYTHING = "delete_everything"
    DETECT_SOURCE = "detect_source"  # POST /api/sources/add-url: worker fetches the careers URL (egress)


# --------------------------------------------------------------------------- shared field types

# Host (no userinfo), optional port, optional path/query/fragment; IDN hosts arrive punycoded.
# https only; no userinfo; host = dot-separated labels of 1..63 letters, digits and inner hyphens (no empty label, at most
# 253 characters); optional port 1..65535. A URL outside this shape has no usable url key (the ingest keys would be empty).
_HOST_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_PORT = r"(?:6553[0-5]|655[0-2]\d|65[0-4]\d{2}|6[0-4]\d{3}|[1-5]\d{4}|[1-9]\d{0,3})"
_HTTPS_URL = re.compile(rf"^https://(?=[A-Za-z0-9.-]{{1,253}}(?:[:/?#]|\Z)){_HOST_LABEL}(?:\.{_HOST_LABEL})*(?::{_PORT})?(?:[/?#]\S*)?\Z")
_HTML_TAG = re.compile(r"<\s*(?:[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?|/\s*[A-Za-z][A-Za-z0-9-]*\s*|!--.*?--|![A-Za-z][^<>]*)>", re.S)


def _https_only(value: str) -> str:
    if not _HTTPS_URL.match(value):
        raise ValueError("must be an absolute https:// URL")
    return value


def _no_html(value: str) -> str:
    if _HTML_TAG.search(value):
        raise ValueError("HTML is not accepted; send visible text only")
    return value


# Written by the protocol itself; an input or output with one of these names could overwrite it.
RESERVED_SPOOL_NAMES = frozenset({"request.json", "result.json"})


def _spool_name(value: str) -> str:
    if value in RESERVED_SPOOL_NAMES:
        raise ValueError(f"{value!r} is reserved by the spool protocol")
    return value


HttpsUrl = Annotated[str, StringConstraints(min_length=9, max_length=2048), AfterValidator(_https_only)]
PlainText = Annotated[str, AfterValidator(_no_html)]
# First character alphanumeric: a leading '-' would be read as an option by latexmk/pdftotext (e.g. -shell-escape).
SpoolFileName = Annotated[
    str,
    StringConstraints(pattern=r"^[a-z0-9][a-z0-9_.-]{0,63}$"),
    AfterValidator(_spool_name),
    Field(json_schema_extra={"not": {"enum": sorted(RESERVED_SPOOL_NAMES)}}),
]
CountryCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]
CurrencyCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
JobId = Annotated[str, StringConstraints(pattern=r"^J-\d{4,}$")]
Workplace = Literal["remote", "hybrid", "onsite"]


def _remote_scope(value: list[str]) -> list[str]:
    if "worldwide" in value and len(value) > 1:
        raise ValueError("'worldwide' cannot be combined with regions")
    if len(set(value)) != len(value):
        raise ValueError("remote scope entries must be unique")
    return value


# Where a remote role may be done from: ["worldwide"], regions (EMEA, MENA, GCC, EU, APAC, LATAM, AMERICAS)
# and/or ISO 3166-1 alpha-2 countries (["US", "CA"]). None = not stated. Used by the YC/HN location rule.
RemoteRegion = Annotated[str, StringConstraints(pattern=r"^(worldwide|EMEA|MENA|GCC|EU|APAC|LATAM|AMERICAS|[A-Z]{2})$")]
RemoteScope = Annotated[list[RemoteRegion], Field(min_length=1, max_length=10), AfterValidator(_remote_scope)]
PayPeriod = Literal["hour", "day", "week", "month", "year"]

FlagCode = Literal[
    "visa_not_offered",
    "language_mismatch",
    "location_mismatch",
    "seniority_mismatch",
    "comp_below_floor",
    "comp_not_disclosed",
    "agency_posting",
    "stale_posting",
    "repost",
    "vague_description",
    "unpaid_or_commission_only",
    "relocation_required",
    "security_clearance",
    "suspicious_contact",
    "excluded_company",
    "non_target_role",
    "contract_only",
    "injection_attempt",
]

# SecretName: what the user manages through PUT/DELETE/GET /api/secrets and what SecretInfo lists.
# InternalSecretName: rows the app writes for itself; the secrets API never names, lists or accepts them.
# SecretStore (A9) and contracts.env.secrets_aad take every StoredSecretName.
SecretName = Literal[
    "ai:anthropic", "ai:gemini", "ai:openai_compatible", "apollo", "gmail:client_id", "gmail:client_secret", "gmail:refresh_token",
    "claude_bridge_token",  # WP12: authenticates the app to the user-run Claude CLI bridge (provider `claude_cli`)
]
InternalSecretName = Literal["gmail:oauth_pending", "gmail:followup_refresh_token"]  # WP9: PKCE verifier + one-time OAuth code, deleted after the exchange
StoredSecretName = SecretName | InternalSecretName
USER_SECRET_NAMES: tuple[str, ...] = (
    "ai:anthropic", "ai:gemini", "ai:openai_compatible", "apollo", "gmail:client_id", "gmail:client_secret", "gmail:refresh_token",
    "claude_bridge_token",
)
INTERNAL_SECRET_NAMES: tuple[str, ...] = ("gmail:oauth_pending", "gmail:followup_refresh_token")
SECRET_NAMES: tuple[str, ...] = (*USER_SECRET_NAMES, *INTERNAL_SECRET_NAMES)
SecretStatus = Literal["untested", "ok", "invalid_key", "no_credit", "rate_limited", "org_not_allowed", "network"]


# --------------------------------------------------------------------------- postings

class ListingIdentity(Contract):
    ats_provider: str = Field(min_length=1, max_length=40)
    board_slug: str = Field(min_length=1, max_length=200)
    posting_id: str = Field(min_length=1, max_length=200)


class Salary(Contract):
    min: float | None = Field(None, ge=0)
    max: float | None = Field(None, ge=0)
    currency: CurrencyCode | None = None
    period: PayPeriod | None = None
    text: str | None = Field(None, max_length=200)


class Trust(Contract):
    score: float = Field(ge=0, le=1)
    flags: list[Annotated[str, StringConstraints(max_length=40)]] = Field(default_factory=list, max_length=20)


PostingOrigin = Literal["scanner", "alerts_rss", "gmail", "extension", "guest_cli", "helper", "paste", "url", "import"]


class NormalizedPosting(Contract):
    """What EVERY source becomes before ingest (scanner, alerts, extension, contrib CLI, paste, URL, import)."""

    origin: PostingOrigin
    source_id: int | None
    source_label: str = Field(max_length=80)
    title: str = Field(min_length=1, max_length=300)
    company: str = Field(min_length=1, max_length=200)
    url: HttpsUrl
    apply_url: HttpsUrl | None
    location: str | None = Field(None, max_length=200)
    country: CountryCode | None = None
    workplace: Workplace | None
    remote_scope: RemoteScope | None = None
    posted_at: datetime | None
    closes_at: datetime | None
    requisition_id: str | None = Field(None, max_length=100)
    listing_identity: ListingIdentity | None
    salary: Salary | None
    language: str | None = Field(None, max_length=8)
    description_text: str = Field(max_length=60000)
    description_html_raw: str | None = Field(None, max_length=120000)
    trust: Trust | None
    is_agency: bool = False

    @classmethod
    def from_ingest(cls, posting: IngestPosting) -> NormalizedPosting:
        """Map an A6 ingest body (extension, contrib CLI, helper) to the shape every source lands in `inbox` as.

        capture.method -> origin (INGEST_METHOD_ORIGIN); source -> source_label; capture.page_url -> url;
        salary_text -> Salary(text=...) unparsed; posted_at (a date) -> midnight UTC; source_job_id ->
        ListingIdentity(ats_provider=source, board_slug=<page host>, posting_id=source_job_id). Fields the
        ingest body does not carry (country, language, trust, html, closes_at, requisition_id) stay None.
        """
        listing = None
        if posting.source_job_id:
            host = posting.capture.page_url.split("/", 3)[2].split(":")[0].lower()
            listing = ListingIdentity(ats_provider=posting.source, board_slug=host, posting_id=posting.source_job_id)
        posted = datetime.combine(posting.posted_at, time.min, tzinfo=timezone.utc) if posting.posted_at else None
        return cls(
            origin=INGEST_METHOD_ORIGIN[posting.capture.method],
            source_id=None,
            source_label=INGEST_SOURCE_LABELS[posting.source],
            title=posting.title,
            company=posting.company,
            url=posting.capture.page_url,
            apply_url=posting.apply_url,
            location=posting.location,
            country=None,
            workplace=posting.workplace,
            posted_at=posted,
            closes_at=None,
            requisition_id=None,
            listing_identity=listing,
            salary=Salary(text=posting.salary_text) if posting.salary_text else None,
            language=None,
            description_text=posting.description_text,
            description_html_raw=None,
            trust=None,
            is_agency=False,
        )


# inbox.payload is exactly InboxPayload.model_dump(mode="json") serialised as JSON (write with
# inbox_payload_json, read with parse_inbox_payload). WP2 and WP9 write it, WP3 reads it.
InboxPayload = NormalizedPosting


def inbox_payload_json(posting: NormalizedPosting) -> str:
    return posting.model_dump_json()


def parse_inbox_payload(text: str | bytes) -> NormalizedPosting:
    return NormalizedPosting.model_validate_json(text)


class IngestResult(Contract):
    status: Literal["new", "merged", "duplicate", "rejected"]
    job_id: JobId | None
    reasons: list[str] = Field(default_factory=list, max_length=20)


# --------------------------------------------------------------------------- scoring

Score1to5 = Annotated[int, Field(ge=1, le=5)]


class TriageOutput(Contract):
    """Emitted by the LLM; code computes triage_5 (0.35/0.25/0.25/0.15, -0.5 per soft flag, DQ cap 2.5)."""

    archetype_fit: Score1to5 | None
    comp_fit: Score1to5 | None
    location_fit: Score1to5 | None
    cv_match: Score1to5 | None
    soft_flags: list[FlagCode] = Field(max_length=6)
    hard_dq: FlagCode | None
    reason: str = Field(max_length=200)


GateVerdict = Literal["PASS", "FAIL", "FLAG"]
DimensionId = Literal["skills_match", "experience_level", "culture_behavioral", "career_direction", "compensation"]


class AdvertisedComp(Contract):
    min: float | None = Field(None, ge=0)
    max: float | None = Field(None, ge=0)
    currency: CurrencyCode | None = None
    period: PayPeriod | None = None


class PostingSummary(Contract):
    company: str = Field(max_length=200)
    role: str = Field(max_length=300)
    location: str | None = Field(max_length=200)
    workplace_type: Workplace | None
    posting_language: str | None = Field(max_length=8)
    advertised_comp: AdvertisedComp | None = None
    deadline: date | None = None


class Gate(Contract):
    verdict: GateVerdict
    note: str = Field(max_length=200)
    quote: str | None = Field(None, max_length=400)


class LanguageGate(Gate):
    required: list[str] = Field(default_factory=list, max_length=8)


class Gates(Contract):
    eligibility: Gate
    language: LanguageGate
    location: Gate
    work_auth: Gate


class Evidence(Contract):
    quote: str = Field(max_length=400)
    source: Literal["jd", "profile"]


class Dimension(Contract):
    id: DimensionId
    score_0_100: int = Field(ge=0, le=100)
    evidence_level: Literal["supported", "partial", "unknown"]
    rationale: str = Field(max_length=240)
    evidence: list[Evidence] = Field(default_factory=list, max_length=6)


class Requirement(Contract):
    requirement: str = Field(max_length=200)
    jd_quote: str = Field(max_length=400)
    importance: Literal["critical", "high", "meaningful", "preferred", "low_signal"]
    evidence_tier: Literal["stated", "structural", "inferred"]
    match: Literal["yes", "partial", "no", "unknown"]  # yes and partial count only with fact_ids of confirmed facts
    fact_ids: list[int] = Field(default_factory=list, max_length=12)


class RiskFlag(Contract):
    code: FlagCode
    severity: Literal["hard", "soft"]
    quote: str | None = Field(None, max_length=400)


class LegitimacySignal(Contract):
    code: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    note: str = Field(max_length=160)


class Legitimacy(Contract):
    tier: Literal["high_confidence", "proceed_with_caution", "suspicious"]
    signals: list[LegitimacySignal] = Field(default_factory=list, max_length=8)


class StrengthGap(Contract):
    text: str = Field(max_length=240)
    kind: Literal["existing", "supported_by_resume", "gap"]
    skill_tag: str | None = Field(None, max_length=60)
    fact_ids: list[int] = Field(default_factory=list, max_length=6)  # the confirmed facts behind a strength


class Evaluation(Contract):
    """Model output of the evaluate step (port plan 3.3). Quotes are verified server-side; math is done in code."""

    schema_version: Literal[1] = 1
    rubric_version: str = Field(max_length=40)
    prompt_version: str = Field(max_length=40)
    posting: PostingSummary
    gates: Gates
    dimensions: list[Dimension] = Field(min_length=5, max_length=5)  # exactly one per DimensionId (validated below)
    requirements: list[Requirement] = Field(max_length=12)
    risk_flags: list[RiskFlag] = Field(default_factory=list, max_length=12)
    legitimacy: Legitimacy
    strengths: list[StrengthGap] = Field(max_length=3)  # empty when there is none: a minimum would make a model invent one
    gaps: list[StrengthGap] = Field(max_length=3)
    archetype: str = Field(max_length=80)
    positioning_band: Literal["challenge", "target", "safety_net", "out_of_scope"]
    next_action: Literal["apply", "tailor_and_apply", "research_first", "review", "skip"]

    @model_validator(mode="after")
    def _one_of_each_dimension(self) -> Evaluation:
        ids = [dimension.id for dimension in self.dimensions]
        if len(set(ids)) != len(ids):
            raise ValueError("dimensions must have unique ids")
        return self


class VerifiedGates(Gates):
    """The model's four gates as resolved in code, plus the two that only code decides (null in rows stored before them)."""

    experience: Gate | None = None  # years of experience and of leadership
    education: Gate | None = None  # degree level


class VerificationNote(Contract):
    code: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    note: str = Field(max_length=300)


class Verification(Contract):
    """What code found when it compared the model's answer with the posting and the confirmed facts."""

    total_months: int | None = Field(None, ge=0)  # confirmed work, overlaps counted once; null when not known
    professional_months: int | None = Field(None, ge=0)
    internship_months: int | None = Field(None, ge=0)
    highest_degree: Literal["bachelor", "master", "phd"] | None = None
    score_cap: int | None = Field(None, ge=0, le=100)  # the highest score the unmet or unproven requirements allow
    notes: list[VerificationNote] = Field(default_factory=list, max_length=24)


class VerifiedEvaluation(Evaluation):
    """The evaluation as stored in job_scores and shown (GET /api/jobs/{id}/evaluation): only what code could verify."""

    gates: VerifiedGates
    verification: Verification | None = None


class ScoreRecord(Contract):
    """Computed by code (never trusted from the model) and stored in job_scores."""

    fit_100: int = Field(ge=0, le=100)
    score_5: float = Field(ge=0, le=5)
    band: Literal["strong_apply", "apply", "consider", "skip"]
    verdict: str = Field(max_length=40)
    confidence: Literal["high", "medium", "low"]
    penalties: int = Field(ge=0, le=30)
    weights_used: dict[str, float]


class JobScore(Contract):
    """One `job_scores` row as GET /api/jobs/{id}/scores returns it (newest first). Mirrors the columns the UI may see:
    `input_hash`, `run_step_id` and the evaluation JSON (its own endpoint) stay server-side. Triage rows only carry
    `triage_5`; evaluate rows carry the computed record plus gates and flags. WP3 writes it, WP1 never edits it."""

    id: int
    job_id: JobId
    scorer: Literal["rules", "triage", "evaluate", "import_career_ops", "import_ai_job_search"]
    fit_100: int | None = Field(None, ge=0, le=100)
    score_5: float | None = Field(None, ge=0, le=5)
    band: str | None = Field(None, max_length=20)
    verdict: str | None = Field(None, max_length=40)
    confidence: str | None = Field(None, max_length=20)
    gates: dict[str, Any] | None = None
    risk_flags: list[dict[str, Any]] | None = Field(None, max_length=20)
    legitimacy_tier: str | None = Field(None, max_length=40)
    triage_5: float | None = Field(None, ge=0, le=5)
    weights: dict[str, float] | None = None
    penalties: int | None = Field(None, ge=0, le=100)
    rubric_version: str | None = Field(None, max_length=40)
    prompt_version: str | None = Field(None, max_length=40)
    profile_version: int | None = Field(None, ge=0)
    model: str | None = Field(None, max_length=80)
    tokens_in: int | None = Field(None, ge=0)
    tokens_out: int | None = Field(None, ge=0)
    filter_fail: list[str] | None = Field(None, max_length=20)
    created_at: datetime


# --------------------------------------------------------------------------- CV tailoring (port plan 4, step 4)

class SlotText(Contract):
    slot_id: str | None = Field(max_length=64)
    text: str = Field(max_length=400)
    fact_ids: list[int] = Field(min_length=1, max_length=12)


class EntryEdit(Contract):
    entry_id: str = Field(max_length=64)
    bullets: list[SlotText] = Field(max_length=12)
    dropped_slot_ids: list[str] = Field(default_factory=list, max_length=24)


class SkillsEdit(Contract):
    slot_id: str = Field(max_length=64)
    items: list[str] = Field(max_length=40)


class TailoredCV(Contract):
    """No field exists for header, dates, employer, title or education: those cannot change by construction."""

    summary: SlotText | None
    entries: list[EntryEdit] = Field(max_length=20)
    skills: list[SkillsEdit] = Field(max_length=12)


class GuardCheck(Contract):
    code: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    severity: Literal["block", "warn", "info"]
    message: str = Field(max_length=300)
    slot_id: str | None = Field(None, max_length=64)


class GuardReport(Contract):
    """cv_guard + fact gate result for one tailored CV (documents.guard_report, GET /api/jobs/{id}/guard-report)."""

    ok: bool
    base_used: bool = False
    fallbacks: int = Field(0, ge=0)
    pages: int | None = Field(None, ge=0)
    checks: list[GuardCheck] = Field(default_factory=list, max_length=200)


# --------------------------------------------------------------------------- settings, AI, caps

DEFAULT_MODELS: dict[Tier, str] = {
    Tier.TRIAGE: "claude-haiku-5-5",
    Tier.SCORE: "claude-sonnet-5-5",
    Tier.TAILOR: "claude-sonnet-5-5",
}
QUALITY_MODEL = "claude-opus-5-5"


class Caps(Contract):
    usd_per_run: float = Field(1.0, ge=0)
    usd_per_day: float = Field(3.0, ge=0)
    usd_per_month: float = Field(25.0, ge=0)
    tokens_per_run: int = Field(150_000, ge=0)
    tokens_per_day: int = Field(400_000, ge=0)


SpendCaps = Caps


class AiSettingsUpdate(Contract):
    """What the client may set (PUT /api/settings); `status` is server-owned (key test, circuit breaker)."""

    provider: Literal["anthropic", "gemini", "ollama", "claude_cli", "openai_compatible"] = "anthropic"
    compatible_base_url: Annotated[str, AfterValidator(normalize_api_base)] | None = None
    compatible_model: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200,
                                                       pattern=r"^[!-~]+$")] | None = None
    models: dict[Tier, str] = Field(default_factory=lambda: dict(DEFAULT_MODELS))
    quality_opus: bool = False
    caps: Caps = Field(default_factory=Caps)


class AiSettings(AiSettingsUpdate):
    status: SecretStatus = "untested"


class ApolloSettings(Contract):
    enabled: bool = False
    credits_per_run: int = Field(10, ge=0, le=10)
    credits_per_day: int = Field(20, ge=0, le=20)


class SourceTiers(Contract):
    """T0 paste/URL/import and T1 alerts are on; T2 extension, T3 guest CLI, T4 profile helper are off by default."""

    t0: bool = True
    t1: bool = True
    t2: bool = False
    t3: bool = False
    t4: bool = False


class WizardState(Contract):
    """settings.wizard; GET/PUT /api/wizard (resumable first-run wizard, steps 0-9)."""

    step: int = Field(0, ge=0, le=9)
    completed_steps: list[Annotated[int, Field(ge=0, le=9)]] = Field(default_factory=list, max_length=10)
    data: dict[str, Any] = Field(default_factory=dict)


class Settings(Contract):
    privacy_ack_version: str | None = Field(None, max_length=20)
    ack_at: datetime | None = None
    wizard: WizardState = Field(default_factory=WizardState)
    ai: AiSettings = Field(default_factory=AiSettings)
    apollo: ApolloSettings = Field(default_factory=ApolloSettings)
    sources_tiers: SourceTiers = Field(default_factory=SourceTiers)
    ui: dict[str, Any] = Field(default_factory=dict)


class SettingsUpdate(Contract):
    """Body of PUT /api/settings: no ack_at (server sets it), no AI status, wizard via /api/wizard."""

    privacy_ack_version: str | None = Field(None, max_length=20)
    ai: AiSettingsUpdate = Field(default_factory=AiSettingsUpdate)
    apollo: ApolloSettings = Field(default_factory=ApolloSettings)
    sources_tiers: SourceTiers = Field(default_factory=SourceTiers)
    ui: dict[str, Any] = Field(default_factory=dict)


IntegrationName = Literal["alerts", "gmail", "apollo", "tiers"]
INTEGRATION_NAMES: tuple[str, ...] = ("alerts", "gmail", "apollo", "tiers")

# network_log rows: who made the outbound request and why (contracts A2, LFD egress table).
NetComponent = Literal["worker", "scanner"]
NetPurpose = Literal["job_source", "ai", "apollo", "gmail", "rss", "update"]
NET_COMPONENTS: tuple[str, ...] = ("worker", "scanner")
NET_PURPOSES: tuple[str, ...] = ("job_source", "ai", "apollo", "gmail", "rss", "update")
Hostname = Annotated[
    str, StringConstraints(max_length=253, pattern=r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*$")
]


class NetHit(Contract):
    """One outbound request as the scanner reports it: host only, never a path, query or body."""

    host: Hostname
    status: str = Field(max_length=40)  # HTTP status code or an error code (timeout, dns, tls, blocked)
    bytes: int = Field(ge=0)


class SecretPut(Contract):
    """Write-only body of PUT /api/secrets/{name}; the value is never echoed, logged or returned."""

    value: SecretStr = Field(min_length=1, max_length=4096)
    compatible_base_url: Annotated[str, AfterValidator(normalize_api_base)] | None = None


class SecretInfo(Contract):
    name: SecretName
    last4: str | None = Field(max_length=4)
    status: SecretStatus


# --------------------------------------------------------------------------- profile and facts

class SalaryExpectation(Contract):
    min: float | None = Field(None, ge=0)
    max: float | None = Field(None, ge=0)
    currency: CurrencyCode
    period: PayPeriod = "month"


class ProfileUpdate(Contract):
    """Body of PUT /api/profile: `version` (server increments) and base_cv_document_id (set by CV upload) excluded."""

    template_id: str | None = Field(None, max_length=60)
    headline: str | None = Field(None, max_length=200)
    summary: str | None = Field(None, max_length=2000)
    target_titles: list[str] = Field(default_factory=list, max_length=30)
    include_keywords: list[str] = Field(default_factory=list, max_length=100)
    exclude_keywords: list[str] = Field(default_factory=list, max_length=100)
    role_families: list[str] = Field(default_factory=list, max_length=20)
    target_locations: list[str] = Field(default_factory=list, max_length=30)
    work_modes: list[Workplace] = Field(default_factory=list, max_length=3)
    visa: str | None = Field(None, max_length=200)
    languages: list[str] = Field(default_factory=list, max_length=20)
    hard_filters: dict[str, str | int | float | bool | list[str]] = Field(default_factory=dict)
    excluded_companies: list[str] = Field(default_factory=list, max_length=200)
    min_score: float = Field(APPLY_THRESHOLD, ge=0, le=5)
    max_prepare_per_run: int = Field(5, ge=0, le=50)
    max_score_per_run: int = Field(10, ge=0, le=200)
    salary_expectation: SalaryExpectation | None = None
    rubric_weights: dict[DimensionId, float] | None = None
    max_cv_pages: int = Field(2, ge=1, le=4)
    cover_letters_enabled: bool = False


class Profile(ProfileUpdate):
    version: int = Field(1, ge=1)
    base_cv_document_id: int | None = None


FactKind = Literal[
    "contact", "experience", "education", "project", "skill", "certification", "award", "metric", "bullet", "link",
    "language",
]


class FactCard(Contract):
    """One fact_base row. Generators see only status == 'confirmed'."""

    id: int | None = None
    kind: FactKind
    data: dict[str, Any]
    source_document_id: int | None = None
    source_quote: str | None = Field(None, max_length=2000)
    status: Literal["unverified", "confirmed", "rejected"] = "unverified"
    provenance: Literal["cv_quote", "user_typed", "derived_unverified", "user_cannot_confirm"]
    confirmed_at: datetime | None = None
    supersedes: int | None = None
    ord: int | None = None


class FactPatch(Contract):
    """Body of PATCH /api/facts/{id}: only the data and the review status; provenance and quotes are server-owned."""

    data: dict[str, Any] | None = None
    status: Literal["unverified", "confirmed", "rejected"] | None = None


# --------------------------------------------------------------------------- jobs, runs, tasks

class Job(Contract):
    job_id: JobId
    status: JobStatus
    company: str | None = None
    role: str | None = None
    location: str | None = None
    work_mode: str | None = None
    url: HttpsUrl | None = None
    apply_url: HttpsUrl | None = None
    origin: Literal["match", "url", "alert", "board", "import", "paste", "extension"] | None = None
    score_5: float | None = Field(None, ge=0, le=5)
    fit_summary: str | None = None
    cv_flag: str | None = None
    reviewed_at: datetime | None = None
    applied_at: datetime | None = None
    follow_up_due: date | None = None
    notes: str | None = Field(None, max_length=10000)
    created_at: datetime


class JobPatch(Contract):
    status: Literal["Applied", "Skipped", "Interview", "Rejected", "Offer"] | None = None
    notes: str | None = Field(None, max_length=10000)
    applied_at: datetime | None = None
    follow_up_due: date | None = None


RunStatus = Literal["queued", "running", "succeeded", "partial", "failed", "budget_stopped", "skipped_missed", "cancelled"]
StepStatus = Literal["pending", "running", "succeeded", "failed", "skipped", "budget_stopped"]


class Run(Contract):
    id: int
    trigger: Literal["schedule", "manual", "onboarding"]
    slot_utc: datetime | None = None
    dry_run: bool = False
    status: RunStatus
    started_at: datetime | None = None
    finished_at: datetime | None = None
    counts: dict[str, int] = Field(default_factory=dict)
    skipped: list[str] = Field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    est_cost_usd: float = 0.0
    apollo_credits: int = 0
    notes: str | None = None


class RunStep(Contract):
    id: int
    run_id: int
    name: str = Field(max_length=40)
    kind: str | None = None
    job_id: str = ""  # '' = run-level step (tables.RUN_LEVEL_JOB_ID)
    status: StepStatus
    attempts: int = 0
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error_code: str | None = Field(None, max_length=60)
    error_detail: str | None = Field(None, max_length=2000)
    model: str | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None


class RunCreate(Contract):
    dry_run: bool = False


class Task(Contract):
    id: int
    kind: TaskKind
    payload: dict[str, Any] = Field(default_factory=dict)
    status: Literal["queued", "running", "succeeded", "failed"] = "queued"
    result: dict[str, Any] | None = None
    error_code: str | None = Field(None, max_length=60)
    created_at: datetime
    finished_at: datetime | None = None


class TaskRef(Contract):
    task_id: int


class DeleteEverything(Contract):
    confirm: Literal["DELETE EVERYTHING"]


class Health(Contract):
    status: Literal["ok"]
    version: str = Field(max_length=40)


class UsageSummary(Contract):
    """GET /api/usage. Every amount is an estimate; the provider console is the source of truth."""

    today_usd: float
    month_usd: float
    today_tokens: int
    month_tokens: int
    caps: Caps
    is_estimate: Literal[True] = True


# --------------------------------------------------------------------------- A5 scanner <-> worker (camelCase on the wire)

# Field caps are in Unicode code points (Python len). A schema-valid line at every cap, with each character
# taking the most bytes JSON can spend on it (6 for an escaped control character, 4 for an astral one), stays
# under this cap (tested), so no valid posting is dropped for size. The scanner truncates text fields to
# the caps by code points (JS: by UTF-16 units, which is stricter) before serialising, and measures every
# serialised line in UTF-8 bytes: a line over MAX_NDJSON_LINE_BYTES is never sent (truncate, then re-measure).
MAX_NDJSON_LINE_BYTES = 1024 * 1024
ScannerProvider = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")]
SourceStatus = Literal[
    "reachable", "empty", "slug_gone", "network", "auth", "server", "blocked", "robots_disallowed", "timeout",
    "partial", "unverified_zero", "rate_limited",
]


# Why a source brings nothing (or not everything). The first group is written by the scan step, the second comes with the
# seed for sources that are not scanned; `robots_disallowed` can be both.
SourceReason = Literal[
    "no_openings", "no_recent_postings", "more_than_read", "rate_limited", "retry_scheduled", "auto_disabled",
    "robots_disallowed", "js_rendered", "bot_protection", "login_required", "site_unreachable", "page_gone", "no_job_list",
    "no_adapter", "no_local_openings", "board_too_large", "stale_listings",
]


LocationPolicy = Literal["standard", "remote_ok_if_region_allows"]


class SourceConfig(Contract):
    """sources.config. `remote_ok_if_region_allows` (YC/HN sources): a remote posting passes the location filter
    unless its remote_scope names regions that exclude the user's target locations."""

    entry: dict[str, Any] = Field(default_factory=dict)  # portals-style provider block sent to the scanner
    location_policy: LocationPolicy = "standard"


class ScanSource(Contract):
    source_id: int
    provider: ScannerProvider
    entry: dict[str, Any]
    max_pages: int | None = Field(None, ge=1, le=10)  # None: read the whole board; a number only for a quick probe


class ScanRequest(Contract):
    scan_id: UUID
    budget_s: int = Field(600, ge=1, le=3600)
    since_days: int = Field(10, ge=1, le=60)
    sources: list[ScanSource] = Field(max_length=1000)


class ScannerJob(Contract):
    title: str = Field(min_length=1, max_length=300)
    url: HttpsUrl
    applyUrl: HttpsUrl | None = None
    company: str = Field(min_length=1, max_length=200)
    location: str | None = Field(None, max_length=200)
    locations: list[str] = Field(default_factory=list, max_length=20)
    country: CountryCode | None = None
    workplaceType: Workplace | None = None
    remoteScope: RemoteScope | None = None
    postedAt: datetime | None = None
    closesAt: datetime | None = None
    requisitionId: str | None = Field(None, max_length=100)
    language: str | None = Field(None, max_length=8)
    listingIdentity: ListingIdentity | None = None
    salary: Salary | None = None
    descriptionText: str = Field(max_length=12000)
    descriptionHtmlRaw: str | None = Field(None, max_length=120000)  # scripts/styles stripped by the scanner
    trust: Trust


class ScannerJobLine(Contract):
    type: Literal["job"]
    source_id: int
    job: ScannerJob


class SourceResultLine(Contract):
    type: Literal["source_result"]
    source_id: int
    status: SourceStatus
    count: int = Field(ge=0)
    elapsed_ms: int = Field(ge=0)
    http_status: int | None = Field(None, ge=100, le=599)
    truncated: bool = False  # the board lists more than was read
    truncation_reason: str | None = Field(None, pattern=r"^[a-z][a-z-]{0,39}$")  # scanner/README.md lists the values
    pages_read: int = Field(0, ge=0)
    postings_found: int = Field(0, ge=0)  # unique postings on the board, before the since_days filter (count is after it)
    error_code: str | None = Field(None, pattern=r"^[A-Za-z0-9_-]{1,60}$")  # the cause of a failure, e.g. ENOTFOUND


class ScannerNetLine(NetHit):
    """Every request the scanner makes, so the worker can write network_log (the scanner has no DB access)."""

    type: Literal["net"]
    purpose: Literal["job_source"] = "job_source"


class FailedSource(Contract):
    source_id: int
    status: SourceStatus


class SummaryLine(Contract):
    type: Literal["summary"]
    sources_ok: int = Field(ge=0)
    sources_failed: list[FailedSource] = Field(max_length=1000)
    elapsed_s: float = Field(ge=0)


ScannerLine = Annotated[
    Union[ScannerJobLine, SourceResultLine, ScannerNetLine, SummaryLine], Field(discriminator="type")
]
_SCANNER_LINE: TypeAdapter[Any] = TypeAdapter(ScannerLine)


def parse_scanner_line(line: str | bytes) -> ScannerJobLine | SourceResultLine | ScannerNetLine | SummaryLine:
    """Parse one NDJSON line from POST /v1/scan. Raises ValueError (callers skip and count, never fail the scan)."""
    raw = line.encode("utf-8") if isinstance(line, str) else line
    if len(raw) > MAX_NDJSON_LINE_BYTES:
        raise ValueError("scanner line too long")
    return _SCANNER_LINE.validate_python(json.loads(raw))


class FetchPostingRequest(Contract):
    url: HttpsUrl


class FetchMeta(Contract):
    final_url: HttpsUrl
    robots: Literal["allowed", "disallowed", "unreadable"]
    jsonld: bool
    hosts: list[NetHit] = Field(max_length=20)  # every request made for this fetch (robots, redirects, page)


class FetchPostingResponse(Contract):
    job: ScannerJob
    fetch_meta: FetchMeta


class LivenessQuery(Contract):
    url: HttpsUrl
    provider: ScannerProvider | None = None
    listingIdentity: ListingIdentity | None = None


class LivenessRequest(Contract):
    items: list[LivenessQuery] = Field(max_length=200)


class LivenessItem(Contract):
    url: HttpsUrl
    state: Literal["live", "expired", "uncertain"]
    reason_code: str = Field(pattern=r"^[a-z0-9_]{1,40}$")


class LivenessResponse(Contract):
    items: list[LivenessItem] = Field(max_length=200)
    hosts: list[NetHit] = Field(max_length=1000)  # every request made for this check


class ProviderInfo(Contract):
    id: ScannerProvider
    version: str = Field(max_length=40)


# --------------------------------------------------------------------------- A6 click-to-save / contrib ingest (BSO 8.3)

MAX_INGEST_BODY_BYTES = 512 * 1024
INGEST_RATE_PER_MINUTE = 30
INGEST_MIN_SPACING_S = 2


class IngestCapture(Contract):
    method: Literal["extension_click", "helper_search", "email", "guest_cli", "paste"]
    tool_version: str = Field(pattern=r"^[0-9A-Za-z.+-]{1,32}$")
    captured_at: datetime
    page_url: HttpsUrl
    page_title: PlainText | None = Field(None, max_length=300)


class IngestExtraction(Contract):
    method: Literal["jsonld", "selectors", "text"]
    confidence: Literal["high", "medium", "low"]
    missing: list[str] = Field(default_factory=list, max_length=20)


class IngestPosting(Contract):
    """Body of POST /api/ingest/v1/postings. No HTML accepted; unknown fields rejected (422); idempotent on `id`."""

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True, serialize_by_alias=True)

    id: UUID
    schema_version: Literal[1] = Field(alias="schema")
    capture: IngestCapture
    source: Literal["linkedin", "indeed", "wellfound", "hiringcafe", "other"]
    source_job_id: str | None = Field(None, max_length=200)
    title: PlainText = Field(min_length=1, max_length=300)
    company: PlainText = Field(min_length=1, max_length=200)
    company_url: HttpsUrl | None = None
    location: PlainText | None = Field(None, max_length=200)
    workplace: Workplace | None = None
    employment_type: Literal["full_time", "contract"] | None = None
    posted_at: date | None = None
    apply_url: HttpsUrl | None = None
    salary_text: PlainText | None = Field(None, max_length=200)
    description_text: PlainText = Field(max_length=60000)
    extraction: IngestExtraction


INGEST_METHOD_ORIGIN: dict[str, PostingOrigin] = {
    "extension_click": "extension",
    "helper_search": "helper",
    "guest_cli": "guest_cli",
    "email": "import",
    "paste": "paste",
}
INGEST_SOURCE_LABELS: dict[str, str] = {
    "linkedin": "LinkedIn", "indeed": "Indeed", "wellfound": "Wellfound", "hiringcafe": "hiring.cafe", "other": "Other",
}

WallKind = Literal["login", "captcha", "human_check", "blocked", "rate_limited", "extraction_failed"]


class IngestEvent(Contract):
    """Body of POST /api/ingest/v1/events (BSO 8.4)."""

    type: Literal["wall"]
    source: Literal["linkedin", "indeed", "wellfound", "hiringcafe", "other"]
    wall: WallKind
    url: HttpsUrl
    at: datetime
    evidence: PlainText = Field(max_length=300)


class IngestResponse(Contract):
    status: Literal["new", "merged", "duplicate", "queued"]
    job_id: JobId | None = None


class ErrorList(Contract):
    errors: list[str] = Field(max_length=50)


class RetryAfter(Contract):
    retry_after: int = Field(ge=1)


# --------------------------------------------------------------------------- A7 render spool

RenderErrorCode = Literal["timeout", "latex_error", "too_many_pages", "bad_input", "too_large", "forbidden_package"]
MAX_RENDER_INPUT_BYTES = 5 * 1024 * 1024


class RenderLimits(Contract):
    timeout_s: int = Field(60, ge=1, le=120)
    max_pages: int = Field(2, ge=1, le=10)
    max_input_bytes: int = Field(MAX_RENDER_INPUT_BYTES, ge=1, le=MAX_RENDER_INPUT_BYTES)


class RenderRequest(Contract):
    """$SPOOL/in/<id>/request.json, written to <id>.tmp/ first and renamed (atomic)."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        populate_by_name=True,
        serialize_by_alias=True,
        # The render watcher (stdlib only) validates against the JSON schema: state the compile rule there too.
        json_schema_extra={
            "if": {"properties": {"op": {"const": "compile"}}},
            "then": {"properties": {"main": {"pattern": "\\.tex$"}}},
        },
    )

    schema_version: Literal[1] = Field(alias="schema")
    id: UUID
    op: Literal["compile", "extract"]
    main: SpoolFileName
    inputs: list[SpoolFileName] = Field(min_length=1, max_length=32)
    limits: RenderLimits = Field(default_factory=RenderLimits)

    @model_validator(mode="after")
    def _main_is_an_input(self) -> RenderRequest:
        if self.main not in self.inputs:
            raise ValueError("main must be one of inputs")
        if self.op == "compile" and not self.main.endswith(".tex"):
            raise ValueError("compile needs a .tex main file")
        if len(set(self.inputs)) != len(self.inputs):
            raise ValueError("input names must be unique")
        return self


class RenderResult(Contract):
    """$SPOOL/out/<id>/result.json, written to <id>.tmp/ first and renamed (atomic)."""

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True, serialize_by_alias=True)

    schema_version: Literal[1] = Field(alias="schema")
    id: UUID
    ok: bool
    error_code: RenderErrorCode | None
    outputs: list[SpoolFileName] = Field(max_length=8)
    pages: int | None = Field(None, ge=0)
    log_tail: str = Field("", max_length=4000)  # paths stripped by render

    @model_validator(mode="after")
    def _ok_xor_error(self) -> RenderResult:
        if self.ok == (self.error_code is not None):
            raise ValueError("ok results carry no error_code; failed results must carry one")
        if self.ok and not self.outputs:
            raise ValueError("ok results name at least one output")
        return self
