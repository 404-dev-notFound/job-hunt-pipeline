"""Per-step data models of the wizard (the shape of WizardState.data[<key>]).

Every model forbids unknown fields, so a pasted API key (or any field the server owns, such as the AI test
status or the acknowledgement time) is a validation error, never silently stored.
"""
from __future__ import annotations

from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AfterValidator, Field, StringConstraints, TypeAdapter, field_validator, model_validator

from contracts.api_models import IanaZone, SlotTime
from contracts.models import AiSettingsUpdate, Contract, PlainText

# Wizard screens (LFD section 3) and the key each stores under WizardState.data.
STEP_KEYS: dict[int, str] = {
    0: "privacy", 1: "ai", 2: "apollo", 3: "cv", 4: "hunt", 5: "schedule", 6: "sources", 7: "gmail", 8: "boards", 9: "enable",
}
STEP_BY_KEY: dict[str, int] = {key: number for number, key in STEP_KEYS.items()}
# The user cannot move past these until they are complete; every other step may be skipped.
REQUIRED_STEPS: tuple[int, ...] = (0, 1, 4, 5)
# Written by the server only (task ids, the LLM proposal); anything the client sends under these keys is dropped.
SERVER_KEYS: frozenset[str] = frozenset({"tasks", "proposal", "proposal_for"})
RISKY_TIERS: tuple[str, ...] = ("t2", "t3", "t4")
MAX_SEED_TOGGLES = 500
MAX_DESCRIPTION_CHARS = 1000


class PrivacyStep(Contract):
    acknowledged: bool
    version: str = Field(max_length=20)


class AiStep(AiSettingsUpdate):
    """Provider, tier models, Opus toggle and spend caps. The key goes to PUT /api/secrets/{name}, never here."""


class ApolloStep(Contract):
    skipped: bool = False
    credits_per_run: int = Field(4, ge=0, le=10)
    max_per_company: int = Field(2, ge=0, le=2)


class CvStep(Contract):
    choice: Literal["uploaded", "skipped"]  # uploads go to POST /api/cv/upload (WP5)


class HuntStep(Contract):
    template_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,59}$")
    other_description: Annotated[PlainText, Field(max_length=MAX_DESCRIPTION_CHARS)] | None = None
    proposal_confirmed: bool = False


def _known_zone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ValueError("unknown time zone") from None
    return value


class ScheduleStep(Contract):
    slot_times: list[SlotTime] = Field(min_length=1, max_length=8)
    tz: Annotated[IanaZone, AfterValidator(_known_zone)] = "UTC"
    catch_up_window_h: int = Field(12, ge=0, le=48)

    @field_validator("slot_times")
    @classmethod
    def _unique(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("slot times must be unique")
        return value


class TiersChoice(Contract):
    """T0 (paste/URL/import) and T1 (alerts) stay on; T2-T4 are off unless the user acknowledges the ToS risk."""

    t2: bool = False
    t3: bool = False
    t4: bool = False


class SourcesStep(Contract):
    disabled_seed_ids: list[Annotated[str, StringConstraints(min_length=1, max_length=120)]] = Field(
        default_factory=list, max_length=MAX_SEED_TOGGLES
    )
    tiers: TiersChoice = Field(default_factory=TiersChoice)
    tos_acknowledged: list[Literal["t2", "t3", "t4"]] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def _risky_tiers_need_the_warning(self) -> SourcesStep:
        for tier in RISKY_TIERS:
            if getattr(self.tiers, tier) and tier not in self.tos_acknowledged:
                raise ValueError(f"{tier} needs its terms-of-service warning acknowledged")
        return self


class GmailStep(Contract):
    choice: Literal["skipped", "guide_read"]  # the OAuth itself is WP9's /api/oauth/gmail/*


class BoardsStep(Contract):
    choice: Literal["skipped", "reviewed"]  # the tier switches live in the sources step


class EnableStep(Contract):
    enable_schedule: bool


STEP_MODELS: dict[str, type[Contract]] = {
    "privacy": PrivacyStep, "ai": AiStep, "apollo": ApolloStep, "cv": CvStep, "hunt": HuntStep,
    "schedule": ScheduleStep, "sources": SourcesStep, "gmail": GmailStep, "boards": BoardsStep, "enable": EnableStep,
}

PLAIN_TEXT: TypeAdapter[str] = TypeAdapter(PlainText)
