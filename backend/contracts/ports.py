"""Cross-package interfaces (contract A4 AI provider layer, A9 service ports).

Wave 1 packages code against these Protocols with fakes; jhp/wiring.py binds
the real implementations in Wave 2. Nothing here performs I/O.
"""
from __future__ import annotations

import importlib
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal, Protocol, get_args, runtime_checkable

from pydantic import AfterValidator, BaseModel, Field

from contracts.models import (
    Contract,
    FetchPostingResponse,
    IngestResult,
    LivenessItem,
    LivenessQuery,
    NormalizedPosting,
    RenderLimits,
    ScannerJobLine,
    ScanRequest,
    ScoreRecord,
    SecretName,
    SecretStatus,
    SourceResultLine,
    SummaryLine,
    Tier,
)

OUTPUT_MODEL_PREFIX = "contracts.models."


def resolve_output_model(dotted: str) -> type[BaseModel]:
    """Map LLMRequest.output_model to its class. Only models defined in contracts.models are allowed."""
    if not dotted.startswith(OUTPUT_MODEL_PREFIX):
        raise ValueError("output_model must name a model in contracts.models")
    name = dotted[len(OUTPUT_MODEL_PREFIX):]
    module = importlib.import_module("contracts.models")
    model = getattr(module, name, None) if name.isidentifier() else None
    if not (isinstance(model, type) and issubclass(model, Contract)):
        raise ValueError(f"unknown contract model {dotted!r}")
    return model


def _valid_output_model(value: str) -> str:
    resolve_output_model(value)
    return value


# --------------------------------------------------------------------------- A4 AI provider interface

class LLMRequest(Contract):
    tier: Tier
    prompt_name: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    prompt_version: str = Field(max_length=40)
    system: str = Field(max_length=20000)
    prefix_blocks: list[str] = Field(default_factory=list, max_length=4)  # cache_control applied to these
    untrusted_text: str = Field(max_length=12000)  # always wrapped in <untrusted_posting> by the adapter
    output_model: Annotated[str, AfterValidator(_valid_output_model)]
    max_output_tokens: int = Field(ge=1, le=32000)
    timeout_s: int = Field(60, ge=1, le=600)
    run_step_id: int | None = None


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
class LLMRouter(Protocol):
    async def complete(self, req: LLMRequest) -> LLMResult:
        """Resolves tier -> model, enforces BudgetGuard, writes the ledger, consults llm_cache."""
        ...


# --------------------------------------------------------------------------- A9 service ports

ScannerLine = ScannerJobLine | SourceResultLine | SummaryLine
FetchResult = FetchPostingResponse


class BuildResult(Contract):
    job_id: str
    base_used: bool
    tex_document_id: int | None
    pdf_document_id: int | None
    guard_report: dict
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
    def put(self, name: SecretName, plaintext: str) -> None: ...

    def get(self, name: SecretName) -> str | None: ...

    def delete(self, name: SecretName) -> None: ...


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
