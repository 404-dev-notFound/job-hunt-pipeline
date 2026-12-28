"""HTTP request/response models of contract A8 (contracts/api_stub.py wires them into openapi.json).

Domain models shared with the worker live in contracts.models; this module holds
the API-only shapes. Every model is frozen and forbids unknown fields.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal, Union

from pydantic import AfterValidator, Field, SecretStr, StringConstraints, field_validator, model_validator

from contracts.env import INGEST_TOKEN_PATTERN
from contracts.models import (
    Contract,
    DimensionId,
    GuardReport,
    Hostname,
    HttpsUrl,
    IntegrationName,
    Job,
    JobId,
    JobStatus,
    LocationPolicy,
    NetComponent,
    NetPurpose,
    PlainText,
    Run,
    RunStatus,
    ScannerProvider,
    SourceConfig,
    SourceReason,
    SourceStatus,
    SourceTiers,
    StepStatus,
    TaskKind,
)

MAX_PAGE_LIMIT = 100

# --------------------------------------------------------------------------- contacts, status history, documents

EmailAddress = Annotated[str, StringConstraints(max_length=254, pattern=r"^[^@\s<>]{1,64}@[A-Za-z0-9.-]{1,189}\.[A-Za-z]{2,24}$")]
ContactSource = Literal["manual", "apollo"]


class ContactCreate(Contract):
    """Body of POST /api/jobs/{id}/contacts (and the payload of ports.ContactsRepo.add)."""

    name: str = Field(min_length=1, max_length=200)
    title: str | None = Field(None, max_length=200)
    email: EmailAddress | None = None
    linkedin_url: HttpsUrl | None = None


class Contact(Contract):
    id: int
    job_id: JobId
    name: str = Field(max_length=200)
    title: str | None = Field(None, max_length=200)
    email: EmailAddress | None = None
    email_status: Literal["verified", "guessed", "unavailable", "unknown"] | None = None
    linkedin_url: HttpsUrl | None = None
    source: ContactSource
    credit_used: int = Field(0, ge=0, le=2)
    email_subject: str | None = Field(None, max_length=200)
    email_body: str | None = Field(None, max_length=4000)
    contacted_at: datetime | None = None
    created_at: datetime


FollowUpState = Literal["scheduled", "drafting", "draft_ready", "sending", "sent", "replied", "cancelled",
                        "failed", "delivery_unknown"]


class FollowUpSchedule(Contract):
    contact_id: int = Field(ge=1, le=2**63 - 1)
    due_at: datetime
    channel: Literal["gmail", "linkedin"]
    gmail_message_id: Annotated[str, StringConstraints(max_length=250,
        pattern=r"^<?[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+>?$")] | None = None


class FollowUpAction(Contract):
    action: Literal["sent", "replied", "cancelled"]


class FollowUp(Contract):
    job_id: JobId
    contact_id: int | None
    channel: Literal["gmail", "linkedin"]
    status: FollowUpState
    due_at: datetime
    updated_at: datetime
    draft_body: str | None = None
    error_code: str | None = None


class JobActivity(Contract):
    id: int
    at: datetime
    action: str


class StatusEvent(Contract):
    id: int
    job_id: JobId
    from_status: JobStatus | None
    to_status: JobStatus
    source: Literal["user", "system", "import"]
    note: str | None = Field(None, max_length=500)
    at: datetime


DocumentKind = Literal[
    "cv_upload", "base_cv_tex", "tailored_tex", "tailored_pdf", "answers_md", "outreach_md", "cover_md", "launch_html",
    "export_zip",
]


def _relative_path(value: str) -> str:
    parts = value.split("/")
    if value.startswith("/") or any(part in {"", ".", ".."} for part in parts):
        raise ValueError("must be a relative path without empty, '.' or '..' segments")
    return value


# Relative to JHP_DATA_DIR or JHP_WORKSPACE_DIR; no absolute paths, no '..', forward slashes only.
RelativePath = Annotated[
    str, StringConstraints(max_length=500, pattern=r"^[A-Za-z0-9_./-]+$"), AfterValidator(_relative_path)
]
Sha256Hex = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class DocumentCreate(Contract):
    """Payload of ports.DocumentsRepo.add (WP5 implements; WP6 adds launch_html, WP1 adds export_zip)."""

    job_id: JobId | None
    kind: DocumentKind
    path: RelativePath
    sha256: Sha256Hex
    size: int = Field(ge=0)
    mime: str = Field(max_length=100)
    guard_report: GuardReport | None = None


class DocumentInfo(Contract):
    """GET /api/jobs/{id}/documents item. The storage path is never exposed; download by id."""

    id: int
    job_id: JobId | None
    kind: DocumentKind
    file_name: str = Field(max_length=200)
    sha256: Sha256Hex
    size: int = Field(ge=0)
    mime: str = Field(max_length=100)
    created_at: datetime


# --------------------------------------------------------------------------- jobs list, system

class JobsPage(Contract):
    """GET /api/jobs?status&min_score&q&source&page&limit."""

    items: list[Job] = Field(max_length=MAX_PAGE_LIMIT)
    total: int = Field(ge=0)
    page: int = Field(ge=1)
    limit: int = Field(ge=1, le=MAX_PAGE_LIMIT)


class TimeInfo(Contract):
    now: datetime
    tz: str = Field(max_length=64)  # the schedule's IANA zone
    utc_offset_minutes: int = Field(ge=-14 * 60, le=14 * 60)


class VersionInfo(Contract):
    """GET /api/version. Compatibility rules: contracts/__init__.py."""

    app_version: str = Field(max_length=40)
    contract_version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    scanner_protocol: int = Field(ge=1)
    ingest_schema: int = Field(ge=1)
    spool_schema: int = Field(ge=1)


class NetworkLogEntry(Contract):
    """GET /api/network-log item: host only, never paths, queries or bodies."""

    ts: datetime
    component: NetComponent
    host: Hostname
    purpose: NetPurpose
    status: str = Field(max_length=40)
    bytes: int = Field(ge=0)


# --------------------------------------------------------------------------- onboarding

class JobTypeTemplate(Contract):
    """GET /api/templates item (templates/job-types/*.yml, owned by WP8)."""

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,59}$")
    name: str = Field(max_length=80)
    description: str = Field(max_length=400)
    role_families: list[Annotated[str, StringConstraints(max_length=80)]] = Field(max_length=20)
    target_titles: list[Annotated[str, StringConstraints(max_length=80)]] = Field(max_length=30)
    include_keywords: list[Annotated[str, StringConstraints(max_length=60)]] = Field(max_length=100)
    exclude_keywords: list[Annotated[str, StringConstraints(max_length=60)]] = Field(max_length=100)
    rubric_weights: dict[DimensionId, float] | None = None


# --------------------------------------------------------------------------- CV

class CvUploadAccepted(Contract):
    """POST /api/cv/upload (multipart, one file <= 5 MB): stored, then a parse_cv task is queued."""

    document_id: int
    task_id: int


class BaseCvInfo(Contract):
    document_id: int
    kind: Literal["base_cv_tex", "cv_upload"]
    file_name: str = Field(max_length=200)
    slots: int = Field(ge=0)
    bootstrap: bool  # True when the base .tex was generated once from a PDF/DOCX upload
    uploaded_at: datetime


class CvChange(Contract):
    slot_id: str = Field(max_length=64)
    kind: Literal["summary", "bullet", "skills"]
    before: str | None = Field(None, max_length=2000)
    after: str | None = Field(None, max_length=2000)
    fact_ids: list[int] = Field(default_factory=list, max_length=12)


class CvDiff(Contract):
    job_id: JobId
    base_document_id: int
    tailored_document_id: int | None
    base_used: bool
    changes: list[CvChange] = Field(max_length=200)


class ConfirmAllResult(Contract):
    confirmed: int = Field(ge=0)


# --------------------------------------------------------------------------- schedule

SlotTime = Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]
IanaZone = Annotated[str, StringConstraints(max_length=64, pattern=r"^(UTC|[A-Za-z]+(/[A-Za-z0-9_+-]+){1,2})$")]


class ScheduleUpdate(Contract):
    """Body of PUT /api/schedule."""

    slot_times: list[SlotTime] = Field(min_length=1, max_length=8)
    tz: IanaZone = "UTC"
    enabled: bool = False
    paused_until: datetime | None = None
    catch_up_window_h: int = Field(12, ge=0, le=48)


class Schedule(ScheduleUpdate):
    next_run_at: datetime | None = None
    last_run_at: datetime | None = None


# --------------------------------------------------------------------------- sources

SourceScope = Literal["seed", "template", "custom"]
SourceKind = Literal[
    "ats_api", "careers_page", "rss", "json_api", "posting_url", "alerts_rss", "gmail", "extension", "guest_cli", "helper",
]


class Source(Contract):
    id: int
    seed_id: str | None = Field(None, max_length=120)
    seed_version: str | None = Field(None, max_length=40)
    scope: SourceScope
    region: str | None = Field(None, max_length=40)
    name: str = Field(max_length=200)
    sector: str | None = Field(None, max_length=80)
    tier: int | None = Field(None, ge=0, le=4)
    is_agency: bool = False
    kind: SourceKind
    provider: ScannerProvider | None = None
    config: SourceConfig = Field(default_factory=SourceConfig)
    evidence: str | None = Field(None, max_length=500)
    scrape_status: SourceStatus | None = None
    verified_on: date | None = None
    enabled: bool = True
    user_modified: bool = False
    retired: bool = False
    last_ok_at: datetime | None = None
    fail_count: int = Field(0, ge=0)
    job_family: str | None = Field(None, max_length=80)
    status_reason: SourceReason | None = Field(None, description="Why the source brings nothing or not everything (read-only)")
    next_retry_at: datetime | None = Field(None, description="A failing source is left alone until then (read-only)")
    auto_disabled: bool = Field(False, description="Switched off by the app after repeated failures, not by the user (read-only)")
    careers_url: HttpsUrl | None = Field(None, description="The careers page to open in a browser (read-only)")


class SourcePatch(Contract):
    """Body of PATCH /api/sources (bulk enable/disable)."""

    source_ids: list[int] = Field(min_length=1, max_length=1000)
    enabled: bool


class SourcePatchResult(Contract):
    updated: int = Field(ge=0)


class SourceCustom(Contract):
    """Body of POST /api/sources/custom."""

    name: str = Field(min_length=1, max_length=200)
    kind: Literal["ats_api", "careers_page", "rss", "json_api"]
    provider: ScannerProvider
    entry: dict[str, Any] = Field(default_factory=dict)
    region: str | None = Field(None, max_length=40)
    job_family: str | None = Field(None, max_length=80)
    location_policy: LocationPolicy = "standard"


class JobBoard(Contract):
    name: str
    url: HttpsUrl
    group: Literal["Worldwide", "Gulf", "India"]
    scan: SourceCustom | None = None
    seed_id: str | None = None
    note: str | None = None


class AddSourceUrl(Contract):
    """Body of POST /api/sources/add-url: queues a detect_source task (the worker fetches the page)."""

    url: HttpsUrl
    name: str | None = Field(None, max_length=200)


class SourceHealth(Contract):
    source_id: int
    name: str = Field(max_length=200)
    enabled: bool
    status: SourceStatus | None
    last_ok_at: datetime | None
    fail_count: int = Field(ge=0)
    last_count: int | None = Field(None, ge=0)
    last_elapsed_ms: int | None = Field(None, ge=0)
    reason: SourceReason | None = None
    next_retry_at: datetime | None = None


# --------------------------------------------------------------------------- integrations (discriminated by name)

class AlertsConfig(Contract):
    name: Literal["alerts"]
    enabled: bool = False
    feeds: list[HttpsUrl] = Field(default_factory=list, max_length=50)


class GmailConfig(Contract):
    name: Literal["gmail"]
    enabled: bool = False
    sender_allowlist: list[EmailAddress] = Field(default_factory=list, max_length=50)
    send_followups: bool = False


class ApolloConfig(Contract):
    name: Literal["apollo"]
    enabled: bool = False
    credits_per_run: int = Field(10, ge=0, le=10)
    credits_per_day: int = Field(20, ge=0, le=20)


class TiersConfig(SourceTiers):
    name: Literal["tiers"]


IntegrationConfig = Annotated[Union[AlertsConfig, GmailConfig, ApolloConfig, TiersConfig], Field(discriminator="name")]


class IntegrationInfo(Contract):
    """GET/PUT /api/integrations/{name}; the config's `name` must equal the path name."""

    name: IntegrationName
    config: IntegrationConfig
    status: Literal["off", "ok", "error", "needs_reconnect"] = "off"
    last_ok_at: datetime | None = None
    last_error: str | None = Field(None, max_length=200)


# --------------------------------------------------------------------------- paste, import, ingest tokens

class PasteRequest(Contract):
    """Body of POST /api/paste: posting text (no HTML) or one https URL, exactly one of them."""

    text: PlainText | None = Field(None, min_length=1, max_length=60000)
    url: HttpsUrl | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> PasteRequest:
        if (self.text is None) == (self.url is None):
            raise ValueError("send exactly one of text or url")
        return self


class PasteAccepted(Contract):
    status: Literal["queued"]
    inbox_id: int | None = None  # text pastes land in inbox
    task_id: int | None = None  # URL pastes queue a fetch_url task


class ImportResult(Contract):
    """POST /api/import/eml (multipart .eml files) and /api/import/csv (one CSV file)."""

    accepted: int = Field(ge=0)
    rejected: int = Field(ge=0)
    errors: list[Annotated[str, StringConstraints(max_length=200)]] = Field(default_factory=list, max_length=50)


IngestClient = Literal["extension", "contrib"]


class IngestTokenCreate(Contract):
    """Body of POST /api/ingest-tokens. Rotation = DELETE the old token, POST a new one."""

    label: str = Field(min_length=1, max_length=80)
    client: IngestClient  # extension tokens require Origin chrome-extension://$JHP_EXTENSION_ID; contrib: no Origin
    expires_at: datetime | None = None


class IngestTokenInfo(Contract):
    """GET /api/ingest-tokens item: never the token or its hash."""

    id: int
    label: str = Field(max_length=80)
    client: IngestClient
    created_at: datetime
    expires_at: datetime | None = None
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None


class IngestTokenCreated(IngestTokenInfo):
    """Response of POST /api/ingest-tokens: the plaintext token, shown exactly once."""

    token: Annotated[str, StringConstraints(pattern=INGEST_TOKEN_PATTERN)]


class IngestStatus(Contract):
    """GET /api/ingest/v1/status (ingest bearer token): lets the contrib CLI check its tier before any LinkedIn request.

    `accepting` is true when the tier for the token's own client is on (extension: t2, contrib: t3); the CLI must stop
    when it is false. No body is read and nothing is stored.
    """

    client: IngestClient
    tiers: SourceTiers
    accepting: bool

    @model_validator(mode="after")
    def _accepting_matches_the_tier(self) -> IngestStatus:
        tier_on = self.tiers.t2 if self.client == "extension" else self.tiers.t3
        if self.accepting != tier_on:
            raise ValueError("accepting must equal the tier switch of the token's client")
        return self


# --------------------------------------------------------------------------- access session, export result, CV decisions

class SessionLogin(Contract):
    """POST /api/session: the access token from the login link fragment (`#access=...`). Answers 204 and sets the
    `jhp_access` cookie (HttpOnly, SameSite=Strict, Path=/); 401 for a wrong token."""

    token: SecretStr = Field(min_length=10, max_length=200)


class ExportResult(Contract):
    """`Task.result` of a succeeded `export` task: the export_zip document, fetched via /api/documents/{id}/download."""

    document_id: int  # the only field clients may rely on; the rest is informational
    file_name: str | None = Field(None, max_length=200)
    rows: dict[str, int] | None = None  # exported row count per table
    files_included: int | None = Field(None, ge=0)
    files_skipped: int | None = Field(None, ge=0)


CvDecisionValue = Literal["accepted", "dismissed"]


class CvDecision(Contract):
    slot_id: str = Field(min_length=1, max_length=64)  # CvChange.slot_id of the job's current diff
    decision: CvDecisionValue


class CvDecisionsUpdate(Contract):
    """PUT /api/cv/decisions: replaces every decision of one job (an empty list clears them)."""

    job_id: JobId
    decisions: list[CvDecision] = Field(max_length=200)

    @model_validator(mode="after")
    def _one_decision_per_slot(self) -> CvDecisionsUpdate:
        slots = [d.slot_id for d in self.decisions]
        if len(set(slots)) != len(slots):
            raise ValueError("one decision per slot_id")
        return self


class CvDecisionInfo(CvDecision):
    decided_at: datetime


class CvDecisions(Contract):
    job_id: JobId
    decisions: list[CvDecisionInfo] = Field(max_length=200)


# --------------------------------------------------------------------------- Apollo (contract only: planned)

class ApolloSearchRequest(Contract):
    job_id: JobId


class ApolloPerson(Contract):
    """A search hit: no email yet (revealing one spends a credit)."""

    person_id: str = Field(min_length=1, max_length=80)
    name: str = Field(max_length=200)
    title: str | None = Field(None, max_length=200)
    linkedin_url: HttpsUrl | None = None
    has_email: bool = False


class ApolloSearchResult(Contract):
    job_id: JobId
    people: list[ApolloPerson] = Field(max_length=25)


class ApolloRevealRequest(Contract):
    """The human click that spends a credit: `confirm` must be literally true. Never callable from the pipeline."""

    job_id: JobId
    person_id: str = Field(min_length=1, max_length=80)
    confirm: Literal[True]

    @field_validator("confirm", mode="before")
    @classmethod
    def _only_a_real_true(cls, value: object) -> object:
        if value is not True:  # not 1, "true" or "yes": a credit is spent only by an explicit boolean
            raise ValueError("confirm must be the boolean true")
        return value


# --------------------------------------------------------------------------- run activity (GET /api/runs, /api/runs/{id})

class RunSummary(Run):
    """GET /api/runs item: the run plus what a person wants to know at a glance."""

    duration_s: int | None = Field(None, ge=0)  # None: not started; still counting while the run is active
    summary: str = Field(max_length=1000)  # plain English, built from counts by code


class RunStage(Contract):
    """One stage of a run in the order it happens. Per-job stages (scoring, documents) are added up."""

    name: str = Field(max_length=40)
    label: str = Field(max_length=80)
    status: Literal["pending", "running", "succeeded", "partial", "failed", "skipped", "budget_stopped"]
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_s: int | None = Field(None, ge=0)
    message: str | None = Field(None, max_length=500)  # plain English: what came out, or why it was skipped or failed
    error_code: str | None = Field(None, max_length=60)
    error_detail: str | None = Field(None, max_length=2000)  # redacted before it was stored
    jobs_total: int | None = Field(None, ge=0)  # None: the stage does not work job by job
    jobs_done: int | None = Field(None, ge=0)
    jobs_failed: int | None = Field(None, ge=0)


class RunSourceResult(Contract):
    source_id: int
    name: str = Field(max_length=200)
    provider: str | None = None
    status: SourceStatus | Literal["not_reached"]  # not_reached: the scan ended before this source answered
    postings_found: int = Field(ge=0)  # on the board, of any age
    postings_recent: int = Field(ge=0)  # of those, the ones young enough to be looked at
    postings_new: int = Field(ge=0)  # of those, not seen in any earlier scan
    pages_read: int = Field(ge=0)
    truncated: bool = False  # the board lists more than was read
    truncation_reason: str | None = Field(None, max_length=40)
    error_code: str | None = Field(None, max_length=60)
    http_status: int | None = None
    duration_ms: int = Field(ge=0)
    at: datetime


class RunRejectReason(Contract):
    code: str = Field(max_length=60)
    label: str = Field(max_length=80)
    count: int = Field(ge=1)


class RunModelUsage(Contract):
    provider: str
    model: str
    tier: str | None = None
    calls: int = Field(ge=0)
    tokens_in: int = Field(ge=0)
    tokens_out: int = Field(ge=0)
    est_cost_usd: float = Field(ge=0)


class RunAiUsage(Contract):
    calls: int = Field(0, ge=0)
    tokens_in: int = Field(0, ge=0)
    tokens_out: int = Field(0, ge=0)
    est_cost_usd: float = Field(0.0, ge=0)
    models: list[RunModelUsage] = Field(default_factory=list)


class RunDetail(RunSummary):
    """GET /api/runs/{id}: everything the Activity page shows. Ids, counts and our own texts only, never posting or CV text."""

    active: bool
    stages: list[RunStage] = Field(default_factory=list)
    sources_total: int = Field(0, ge=0)  # sources the scan was asked to read; sources holds the ones that answered so far
    sources: list[RunSourceResult] = Field(default_factory=list)
    filtered_out: int = Field(0, ge=0)  # postings rejected by the free filters in this run
    reject_reasons: list[RunRejectReason] = Field(default_factory=list)  # most common first; a posting can have several
    ai: RunAiUsage = Field(default_factory=RunAiUsage)


class RunNetworkHost(Contract):
    """GET /api/runs/{id}/network item: outside connections made during the run, added up per host."""

    component: NetComponent
    host: Hostname
    purpose: NetPurpose
    requests: int = Field(ge=1)
    failed: int = Field(ge=0)
    bytes: int = Field(ge=0)
    last_at: datetime


# --------------------------------------------------------------------------- server-sent events (GET /api/events)

class SseRunStarted(Contract):
    type: Literal["run_started"]
    run_id: int
    trigger: Literal["schedule", "manual", "onboarding"]


class SseRunStep(Contract):
    type: Literal["run_step"]
    run_id: int
    step: str = Field(max_length=40)
    status: StepStatus
    job_id: JobId | None = None


class SseRunFinished(Contract):
    type: Literal["run_finished"]
    run_id: int
    status: RunStatus


class SseTaskFinished(Contract):
    type: Literal["task_finished"]
    task_id: int
    kind: TaskKind
    status: Literal["succeeded", "failed"]


class SseJobUpdated(Contract):
    type: Literal["job_updated"]
    job_id: JobId
    status: JobStatus


class SseHeartbeat(Contract):
    type: Literal["heartbeat"]
    at: datetime


SseEvent = Annotated[
    Union[SseRunStarted, SseRunStep, SseRunFinished, SseTaskFinished, SseJobUpdated, SseHeartbeat],
    Field(discriminator="type"),
]


class SseFrame(Contract):
    """One SSE message: `id: <id>`, `event: <event.type>`, `data: <SseFrame JSON>`. Never carries secrets."""

    id: int = Field(ge=0)
    event: SseEvent
