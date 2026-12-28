"""Cross-package interfaces (contract A4 AI provider layer, A9 service ports).

Wave 1 packages code against these Protocols with fakes; jhp/wiring.py binds
the real implementations in Wave 2. Nothing here performs I/O.
"""
from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal, Protocol, get_args, runtime_checkable

from pydantic import AfterValidator, BaseModel, Field, model_validator

from contracts import llm_outputs, models
from contracts.api_models import ContactCreate, DocumentCreate
from contracts.models import (
    Contract,
    FetchPostingResponse,
    HttpsUrl,
    IngestResult,
    Job,
    JobId,
    JobStatus,
    LivenessItem,
    LivenessQuery,
    NormalizedPosting,
    Profile,
    RenderLimits,
    ScannerJobLine,
    ScannerNetLine,
    ScanRequest,
    ScoreRecord,
    SecretInfo,
    StoredSecretName,
    SecretStatus,
    Settings,
    SourceResultLine,
    SummaryLine,
    Tier,
    Workplace,
)

def _dotted(model: type[BaseModel]) -> str:
    return f"{model.__module__}.{model.__qualname__}"


# The closed set of models an LLM may be asked to emit (LLMRequest.output_model), by dotted name.
LLM_OUTPUT_MODELS: dict[str, type[BaseModel]] = {
    _dotted(m): m
    for m in (
        models.TriageOutput,
        models.Evaluation,
        models.TailoredCV,
        llm_outputs.ParsedCv,
        llm_outputs.ProposedTemplate,
        llm_outputs.AnswersDraft,
        llm_outputs.OutreachDraft,
        llm_outputs.CoverDraft,
    )
}

# WP4's prompts (prompts/<name>.j2) -> the only output model each may request.
PROMPT_OUTPUT_MODELS: dict[str, str] = {
    "triage": _dotted(models.TriageOutput),
    "evaluate": _dotted(models.Evaluation),
    "tailor": _dotted(models.TailoredCV),
    "parse_cv": _dotted(llm_outputs.ParsedCv),
    "propose_template": _dotted(llm_outputs.ProposedTemplate),
    "answers": _dotted(llm_outputs.AnswersDraft),
    "outreach": _dotted(llm_outputs.OutreachDraft),
    "follow_up": _dotted(llm_outputs.OutreachDraft),
    "cover": _dotted(llm_outputs.CoverDraft),
}


def resolve_output_model(dotted: str) -> type[BaseModel]:
    """Map LLMRequest.output_model to its class. Only LLM_OUTPUT_MODELS are allowed."""
    model = LLM_OUTPUT_MODELS.get(dotted)
    if model is None:
        raise ValueError(f"output_model {dotted!r} is not an LLM output model")
    return model


PREFIX_BLOCK_MAX_CHARS = 20000


def _valid_output_model(value: str) -> str:
    resolve_output_model(value)
    return value


# --------------------------------------------------------------------------- A4 AI provider interface

class LLMRequest(Contract):
    tier: Tier
    prompt_name: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    prompt_version: str = Field(max_length=40)
    system: str = Field(max_length=20000)
    # Trusted text only (rubric, profile, confirmed facts); cache_control is applied to these.
    prefix_blocks: list[Annotated[str, Field(max_length=PREFIX_BLOCK_MAX_CHARS)]] = Field(default_factory=list, max_length=4)
    # Posting text and ANY model output derived from a posting: always wrapped in <untrusted_posting>.
    untrusted_text: str = Field(max_length=12000)
    output_model: Annotated[str, AfterValidator(_valid_output_model)]
    max_output_tokens: int = Field(ge=1, le=32000)
    timeout_s: int = Field(60, ge=1, le=600)
    run_step_id: int | None = None

    @model_validator(mode="after")
    def _prompt_matches_output_model(self) -> LLMRequest:
        expected = PROMPT_OUTPUT_MODELS.get(self.prompt_name)
        if expected is not None and expected != self.output_model:
            raise ValueError(f"prompt {self.prompt_name!r} must request {expected}")
        return self


class LLMResult(Contract):
    parsed: dict
    model: str
    tokens_in: int = Field(ge=0)
    tokens_out: int = Field(ge=0)
    tokens_cached: int = Field(0, ge=0)
    est_cost_usd: float = Field(ge=0)


LLMErrorCode = Literal["invalid_key", "no_credit", "rate_limited", "overloaded", "timeout", "bad_output", "budget_stopped", "network"]
LLM_ERROR_CODES: tuple[str, ...] = get_args(LLMErrorCode)


class LLMError(Exception):
    """The only exception an LLMProvider/LLMRouter raises. `code` is machine-readable; never include key material."""

    def __init__(self, code: LLMErrorCode, message: str = "") -> None:
        if code not in LLM_ERROR_CODES:
            raise ValueError(f"unknown LLM error code {code!r}")
        super().__init__(message or code)
        self.code: LLMErrorCode = code


class TestResult(Contract):
    __test__ = False  # not a pytest test class

    ok: bool
    status: SecretStatus
    models: list[str] = Field(default_factory=list)
    detail: str | None = Field(None, max_length=200)


@runtime_checkable
class LLMProvider(Protocol):
    id: str

    async def complete(self, req: LLMRequest) -> LLMResult:
        """Tool-less, schema-constrained call; one repair retry; at most 2 jittered retries on 429/5xx."""
        ...

    async def test_connection(self) -> TestResult:
        """One tiny call plus the model list."""
        ...


@runtime_checkable
class PromptRenderPort(Protocol):
    """Who renders LLMRequest.system, prefix_blocks and the user turn from a versioned prompt (WP4 implements; WP3, WP5
    and WP8 call it instead of writing system text themselves).

    SECURITY: `untrusted_text` is attacker-controlled (postings, CVs, emails) and ends up inside the untrusted
    delimiter (`<untrusted_posting ...>`). The renderer MUST escape that delimiter in it (the closing tag, look-alike
    brackets and homoglyph variants, in any case or spacing) so the text can never close the block, and the tag it
    emits must carry a per-request id the text cannot know. Context values go in the trusted part ONLY when they come
    from confirmed or user-owned data; anything derived from a posting travels inside `untrusted_text`.
    """

    def build_request(self, name: str, *, untrusted_text: str, **context: Any) -> LLMRequest:
        """The ready LLMRequest for prompt `name`; raises ValueError for an unknown prompt or missing context."""
        ...


@runtime_checkable
class LLMRouter(Protocol):
    async def complete(self, req: LLMRequest) -> LLMResult:
        """Resolves tier -> model, enforces BudgetGuard, writes the ledger, consults llm_cache."""
        ...


# --------------------------------------------------------------------------- A9 service ports

ScannerLine = ScannerJobLine | SourceResultLine | ScannerNetLine | SummaryLine  # = models.ScannerLine members
FetchResult = FetchPostingResponse


class BuildResult(Contract):
    job_id: str
    base_used: bool
    tex_document_id: int | None
    pdf_document_id: int | None
    guard_report: models.GuardReport
    fallbacks: int = Field(0, ge=0)


class RenderOutcome(Contract):
    """What RenderClient returns (the spool's result.json is contracts.models.RenderResult)."""

    ok: bool
    error_code: str | None
    files: dict[str, bytes] = Field(default_factory=dict)
    pages: int | None = None
    log_tail: str = Field("", max_length=4000)



@runtime_checkable
class SecretStore(Protocol):
    """WP1 implements it over `secrets`; key-test handlers (WP4, WP9) record results through set_status."""

    def put(self, name: StoredSecretName, plaintext: str) -> None: ...

    def get(self, name: StoredSecretName) -> str | None: ...

    def delete(self, name: StoredSecretName) -> None: ...

    def set_status(self, name: StoredSecretName, status: SecretStatus, tested_at: datetime, error_code: str | None = None) -> None:
        """Writes secrets.status, last_tested_at and last_error_code only."""
        ...

    def list_info(self) -> list[SecretInfo]:
        """Names, last4 and status; never plaintext."""
        ...


# --------------------------------------------------------------------------- repository ports (owner-implemented)
# A package that is not a table's owner writes that table only through these
# Protocols (owner in contracts.tables.REPO_PORTS) or through the column-level
# INSERTs of contracts.tables.SHARED_WRITERS.

class JobSourceRef(Contract):
    source_id: int | None
    label: str = Field(max_length=80)
    url: HttpsUrl


class JobUpsert(Contract):
    """What WP3's match/merge step hands to JobsRepo.create_or_merge (WP3 decides; WP1 writes)."""

    merge_into: JobId | None  # None = create a new job; otherwise merge into this job
    posting_id: int | None
    origin: Literal["match", "url", "alert", "board", "import", "paste", "extension"]
    company: str = Field(min_length=1, max_length=200)
    company_key: str = Field(max_length=200)
    role: str = Field(min_length=1, max_length=300)
    role_key: str = Field(max_length=300)
    location: str | None = Field(None, max_length=200)
    city_key: str | None = Field(None, max_length=100)
    work_mode: Workplace | None = None
    url: HttpsUrl
    apply_url: HttpsUrl | None = None
    listing_key: str | None = Field(None, max_length=300)
    url_keys: list[str] = Field(min_length=1, max_length=10)
    possible_duplicate_of: JobId | None = None
    is_agency: bool = False
    source: JobSourceRef


StatusSource = Literal["user", "system", "import"]


@runtime_checkable
class JobsRepo(Protocol):
    """WP1 implements it over jobs, job_url_keys, job_sources and status_events (callers: WP3, WP5, WP6)."""

    def create_or_merge(self, job: JobUpsert) -> IngestResult:
        """Inserts or merges the job, its url keys and a job_sources row; never changes a USER_OWNED status.

        Merging into a job whose status is in USER_OWNED (Applied, Skipped, Interview, Rejected, Offer) writes ONLY
        new url keys and a job_sources row: no field is filled and possible_duplicate_of is not set, so nothing the
        user sees or edited can change under them. The result is "merged" when a key or source row was added, else
        "duplicate". For any other status a merge also fills empty fields (never overwrites a filled one).
        """
        ...

    def find_by_url_keys(self, url_keys: Sequence[str]) -> dict[str, Job]:
        """Read side for matching: {url_key: the job that owns it} for every KNOWN key; unknown keys are absent.

        Any status is returned, USER_OWNED included (the caller decides what a user-owned match means). At most 50
        keys per call (ValueError above that); duplicates in the input are fine.
        """
        ...

    def jobs_for_company(self, company_key: str, limit: int = 100) -> list[Job]:
        """Read side for company cooldowns and duplicate checks: jobs with this company_key, newest first
        (created_at, then job id), any status. `limit` is 1..200 (ValueError otherwise); an unknown or empty key
        gives []."""
        ...

    def set_score(self, job_id: str, score_5: float, fit_summary: str | None, gaps: str | None) -> None:
        """Writes jobs.score_5, fit_summary and gaps only."""
        ...

    def set_status(self, job_id: str, to_status: JobStatus, source: StatusSource, note: str | None = None) -> bool:
        """Changes jobs.status and appends a status_events row in one transaction.

        Returns False (and writes nothing) when the job's current status is in USER_OWNED and source != 'user'.
        """
        ...

    def mark_prepared(self, job_id: str, cv_flag: str | None, folder: str, prepared_at: datetime) -> None:
        """Writes jobs.cv_flag, folder and prepared_at only."""
        ...

    def mark_reviewed(self, job_id: str, reviewed_at: datetime) -> None:
        """Writes jobs.reviewed_at only (POST /api/jobs/{id}/reviewed)."""
        ...


@runtime_checkable
class ContactsRepo(Protocol):
    """WP1 implements it over `contacts` (callers: WP9 Apollo, WP5 outreach drafts)."""

    def add(self, job_id: str, contact: ContactCreate, source: Literal["manual", "apollo"],
            apollo_person_id: str | None = None, credit_used: int = 0) -> int:
        """Inserts a contact; refuses a third contact per job (MAX_CONTACTS). Returns the contact id."""
        ...

    def set_draft(self, contact_id: int, email_subject: str, email_body: str) -> None:
        """Writes contacts.email_subject and email_body only."""
        ...


SettingsSection = Literal["wizard", "ai", "apollo", "sources_tiers", "ui", "privacy"]


@runtime_checkable
class SettingsRepo(Protocol):
    """WP1 implements it over `settings` (callers: WP8 wizard, WP4 circuit breaker, WP9 integrations)."""

    def get(self) -> Settings: ...

    def update_section(self, section: SettingsSection, patch: dict[str, Any]) -> Settings:
        """Merges `patch` into one section, validates the whole row as Settings, writes it. 'privacy' = ack fields."""
        ...


@runtime_checkable
class ProfileRepo(Protocol):
    """WP8 implements it over `profile` (caller: WP5 CV upload)."""

    def get(self) -> Profile: ...

    def set_base_cv_document(self, document_id: int) -> None:
        """Writes profile.base_cv_document_id only."""
        ...


@runtime_checkable
class DocumentsRepo(Protocol):
    """WP5 implements it over `documents` (callers: WP6 launch_html, WP1 export_zip)."""

    def add(self, doc: DocumentCreate) -> int: ...


@runtime_checkable
class ScannerClient(Protocol):
    def scan(self, req: ScanRequest) -> Iterator[ScannerLine]: ...

    def fetch_posting(self, url: str) -> FetchResult: ...

    def liveness(self, items: list[LivenessQuery]) -> list[LivenessItem]: ...


@runtime_checkable
class IngestService(Protocol):
    def ingest(self, p: NormalizedPosting) -> IngestResult: ...

    def process_inbox(self, limit: int) -> list[IngestResult]: ...


@runtime_checkable
class Scorer(Protocol):
    async def triage(self, job_id: str) -> ScoreRecord: ...

    async def evaluate(self, job_id: str) -> ScoreRecord: ...

    def select_top(self, limit: int) -> list[str]: ...


@runtime_checkable
class CvBuilder(Protocol):
    async def build(self, job_id: str) -> BuildResult:
        """Tailored tex + pdf + guard_report, or base_used."""
        ...


@runtime_checkable
class Drafts(Protocol):
    async def answers(self, job_id: str) -> Path: ...

    async def outreach(self, job_id: str, contact_id: int) -> Path: ...


@runtime_checkable
class RenderClient(Protocol):
    def compile(self, files: dict[str, bytes], limits: RenderLimits) -> RenderOutcome: ...

    def extract(self, name: str, data: bytes) -> str: ...


class ApolloCaps(Contract):
    credits_per_run: int = Field(10, ge=0, le=10)
    credits_per_day: int = Field(20, ge=0, le=20)
    max_per_company: int = Field(2, ge=0, le=2)


@runtime_checkable
class ApolloClient(Protocol):
    def contacts_for(self, job_id: str, caps: ApolloCaps) -> list[int]:
        """Contact ids written to `contacts`; credits ledgered."""
        ...


@runtime_checkable
class AlertsSource(Protocol):
    def poll(self) -> list[NormalizedPosting]:
        """RSS + Gmail alerts."""
        ...


@runtime_checkable
class Clock(Protocol):
    def now(self) -> datetime:
        """Timezone-aware UTC now."""
        ...
