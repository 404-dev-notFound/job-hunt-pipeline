"""LLM output models of the prompts without a domain model in contracts.models (contract A4).

Every prompt WP4 ships has exactly one output model (ports.PROMPT_OUTPUT_MODELS) and
LLMRequest.output_model may only name one of ports.LLM_OUTPUT_MODELS. Model output is
untrusted: every claim carries fact_ids or a source_quote that code verifies
(fact gate, substring check) before anything is stored or shown. Model output derived
from a posting may only be re-fed to a model inside LLMRequest.untrusted_text.
"""
from __future__ import annotations

from typing import Annotated

from pydantic import Field, StringConstraints, model_validator

from contracts.models import Contract, DimensionId, FactKind

OUTREACH_MAX_WORDS = 120
COVER_MAX_WORDS = 350

Short = Annotated[str, StringConstraints(min_length=1, max_length=80)]
Keyword = Annotated[str, StringConstraints(min_length=1, max_length=60)]
FactKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
FactValue = Annotated[str, StringConstraints(max_length=1000)] | int | float | bool | list[Keyword] | None


def _words(text: str) -> int:
    return len(text.split())


class ParsedFact(Contract):
    kind: FactKind
    data: dict[FactKey, FactValue] = Field(max_length=20)
    source_quote: str = Field(min_length=1, max_length=2000)  # must be a substring of the extracted CV text


class ParsedCv(Contract):
    """parse_cv: fact drafts; each becomes an `unverified` FactCard (provenance cv_quote) after the quote check."""

    facts: list[ParsedFact] = Field(min_length=1, max_length=300)
    language: str | None = Field(None, max_length=8)
    warnings: list[Annotated[str, StringConstraints(max_length=200)]] = Field(default_factory=list, max_length=20)


class ProposedTemplate(Contract):
    """propose_template ("Other" job type): shown to the user, never applied unreviewed."""

    name: Short
    role_families: list[Short] = Field(max_length=20)
    target_titles: list[Short] = Field(min_length=1, max_length=30)
    include_keywords: list[Keyword] = Field(max_length=100)
    exclude_keywords: list[Keyword] = Field(max_length=100)
    rubric_weights: dict[DimensionId, float] | None = None
    rationale: str = Field(max_length=600)


class Answer(Contract):
    question: str = Field(min_length=1, max_length=500)
    answer: str = Field(min_length=1, max_length=2000)
    fact_ids: list[int] = Field(max_length=12)


class AnswersDraft(Contract):
    answers: list[Answer] = Field(min_length=1, max_length=20)


class OutreachDraft(Contract):
    subject: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=1200)
    fact_ids: list[int] = Field(max_length=12)

    @model_validator(mode="after")
    def _word_cap(self) -> OutreachDraft:
        if _words(self.body) > OUTREACH_MAX_WORDS:
            raise ValueError(f"outreach body is limited to {OUTREACH_MAX_WORDS} words")
        return self


class CoverDraft(Contract):
    paragraphs: list[Annotated[str, StringConstraints(min_length=1, max_length=1500)]] = Field(min_length=1, max_length=5)
    fact_ids: list[int] = Field(max_length=24)

    @model_validator(mode="after")
    def _word_cap(self) -> CoverDraft:
        if sum(_words(p) for p in self.paragraphs) > COVER_MAX_WORDS:
            raise ValueError(f"cover letter is limited to {COVER_MAX_WORDS} words")
        return self
