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


class FactDatum(Contract):
    """One key/value pair of a parsed fact. Pairs, not an object: under Anthropic structured outputs a free-form
    dict becomes an object with empty `properties`, so the model could only return {}."""

    key: FactKey
    value: FactValue


class RubricWeight(Contract):
    """One dimension weight of a proposed template (a list of pairs for the same reason as FactDatum)."""

    key: DimensionId
    value: float = Field(ge=0, allow_inf_nan=False)


def _reject_duplicate_keys(pairs: list[FactDatum] | list[RubricWeight] | None, what: str) -> None:
    keys = [pair.key for pair in pairs or ()]
    duplicates = sorted({key for key in keys if keys.count(key) > 1})
    if duplicates:
        raise ValueError(f"duplicate {what} key: {', '.join(duplicates)}")


def fact_data_to_dict(data: list[FactDatum]) -> dict[str, FactValue]:
    """ParsedFact.data -> {key: value}, in the order the model returned them (keys are unique by validation)."""
    return {pair.key: pair.value for pair in data}


def fact_data_from_dict(data: dict[str, FactValue]) -> list[FactDatum]:
    """{key: value} -> ParsedFact.data; keys and values are validated like model output."""
    return [FactDatum(key=key, value=value) for key, value in data.items()]


def rubric_weights_to_dict(weights: list[RubricWeight] | None) -> dict[DimensionId, float] | None:
    """ProposedTemplate.rubric_weights -> {dimension id: weight} (None stays None)."""
    return None if weights is None else {pair.key: pair.value for pair in weights}


def rubric_weights_from_dict(weights: dict[DimensionId, float] | None) -> list[RubricWeight] | None:
    """{dimension id: weight} -> ProposedTemplate.rubric_weights (None stays None)."""
    return None if weights is None else [RubricWeight(key=key, value=value) for key, value in weights.items()]


class ParsedFact(Contract):
    kind: FactKind
    data: list[FactDatum] = Field(max_length=20)  # unique keys; fact_data_to_dict() gives the dict
    source_quote: str = Field(min_length=1, max_length=2000)  # must be a substring of the extracted CV text

    @model_validator(mode="after")
    def _unique_keys(self) -> ParsedFact:
        _reject_duplicate_keys(self.data, "data")
        return self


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
    rubric_weights: list[RubricWeight] | None = Field(None, max_length=5)  # unique ids; rubric_weights_to_dict()
    rationale: str = Field(max_length=600)

    @model_validator(mode="after")
    def _unique_dimensions(self) -> ProposedTemplate:
        _reject_duplicate_keys(self.rubric_weights, "rubric_weights")
        return self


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
