"""The wizard state machine behind GET/PUT /api/wizard, the test-ai / test-apollo tasks and the profile.

State lives in settings.wizard (step, completed_steps, data) and is written only through SettingsRepo.
Rules enforced here, each with a test in backend/tests/onboarding:
  * nothing but step 0 is reachable until the current privacy notice is acknowledged;
  * a step may be claimed completed only when its data validates and its precondition holds (the AI step needs a
    successful key test; Apollo needs a saved key unless skipped; 'Other' needs a confirmed proposal; ...);
  * the schedule is switched on only when `gate.schedule_blockers` is empty (one that is already on stays on);
  * the wizard never receives an API key (unknown fields are rejected, errors never echo values);
  * outbound work (key tests, propose_template) is queued as a task, and only after the privacy acknowledgement.
"""
from __future__ import annotations

import hashlib
from collections import Counter
from typing import Any

from pydantic import BaseModel, ValidationError

from contracts.api_models import JobTypeTemplate, ScheduleUpdate
from contracts.llm_outputs import ProposedTemplate
from contracts.models import Profile, ProfileUpdate, Settings, TaskKind, WizardState
from contracts.ports import Clock, SecretStore, SettingsRepo
from jhp.onboarding.gate import schedule_blockers
from jhp.onboarding.ports import FactsReader, ScheduleWriter, SeedLoader, TaskQueue
from jhp.onboarding.privacy import PRIVACY_VERSION
from jhp.onboarding.profile import normalise_profile
from jhp.onboarding.steps import (
    REQUIRED_STEPS, RISKY_TIERS, SERVER_KEYS, STEP_BY_KEY, STEP_KEYS, STEP_MODELS, AiStep, ApolloStep, EnableStep,
    HuntStep, PrivacyStep, ScheduleStep, SourcesStep,
)
from jhp.onboarding.store import SqlProfileRepo
from jhp.onboarding.templates import OTHER_ID, template_catalog

AI_SECRET_FOR = {"anthropic": "ai:anthropic", "gemini": "ai:gemini", "claude_cli": "claude_bridge_token"}

Errors = list[dict[str, Any]]


class WizardInvalid(Exception):
    """422: the request is malformed or claims something untrue. `errors` carry locations and fixed messages only."""

    def __init__(self, errors: Errors) -> None:
        super().__init__(f"{len(errors)} wizard validation error(s)")
        self.errors = errors


class WizardBlocked(Exception):
    """409: a precondition is missing (privacy ack, key, gate). `reasons` are stable codes."""

    def __init__(self, reasons: list[str]) -> None:
        super().__init__(", ".join(reasons))
        self.reasons = reasons


def _safe_errors(exc: ValidationError, prefix: list[Any]) -> Errors:
    return [{"loc": [*prefix, *e["loc"]], "msg": e["msg"]} for e in exc.errors(include_input=False, include_url=False, include_context=False)]


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


class WizardService:
    def __init__(
        self, *, settings: SettingsRepo, profiles: SqlProfileRepo, secrets: SecretStore, tasks: TaskQueue,
        schedule: ScheduleWriter, facts: FactsReader, seed: SeedLoader, clock: Clock, templates_dir=None,
    ) -> None:
        self.settings = settings
        self.profiles = profiles
        self.secrets = secrets
        self.tasks = tasks
        self.schedule = schedule
        self.facts = facts
        self.seed = seed
        self.clock = clock
        self._templates_dir = templates_dir

    # ------------------------------------------------------------------ reads

    def get_state(self) -> WizardState:
        return self.settings.get().wizard

    def templates(self) -> list[JobTypeTemplate]:
        return template_catalog(self._templates_dir)

    def seed_summary(self) -> dict[str, Any]:
        entries = self.seed.load()
        return {
            "total": len(entries),
            "agencies": sum(1 for e in entries if e.is_agency),
            "by_ats": dict(Counter(e.ats for e in entries if e.ats)),
        }

    def get_profile(self) -> Profile:
        return self.profiles.get()

    def save_profile(self, update: ProfileUpdate) -> Profile:
        return self.profiles.update(normalise_profile(update, {t.id for t in self.templates()}))

    # ------------------------------------------------------------------ PUT /api/wizard

    def put_state(self, incoming: WizardState) -> WizardState:
        settings = self.settings.get()
        blocks = self._parse_blocks(incoming.data)
        effective = self._effective_settings(settings, blocks)
        profile = self.profiles.get()
        self._check_enable_gate(blocks, effective, profile)
        completed = sorted(set(incoming.completed_steps))
        self._check_claims(completed, incoming.step, blocks, effective, profile, settings.wizard.data)
        self._apply(blocks, settings, effective)
        data = self._merged_data(blocks, settings.wizard.data)
        self._queue_proposal_if_needed(blocks, effective, data, incoming.step)
        self.settings.update_section("wizard", {"step": incoming.step, "completed_steps": completed, "data": data})
        return self.get_state()

    def _parse_blocks(self, data: dict[str, Any]) -> dict[str, BaseModel]:
        errors: Errors = []
        blocks: dict[str, BaseModel] = {}
        for key, raw in data.items():
            if key in SERVER_KEYS:
                continue
            model = STEP_MODELS.get(key)
            if model is None:
                errors.append({"loc": ["data", key], "msg": "unknown wizard step"})
                continue
            try:
                blocks[key] = model.model_validate(raw)
            except ValidationError as exc:
                errors.extend(_safe_errors(exc, ["data", key]))
        errors.extend(self._cross_checks(blocks))
        if errors:
            raise WizardInvalid(errors)
        return blocks

    def _cross_checks(self, blocks: dict[str, BaseModel]) -> Errors:
        errors: Errors = []
        privacy = blocks.get("privacy")
        if isinstance(privacy, PrivacyStep) and (not privacy.acknowledged or privacy.version != PRIVACY_VERSION):
            errors.append({"loc": ["data", "privacy"], "msg": "acknowledge the current privacy notice"})
        hunt = blocks.get("hunt")
        if isinstance(hunt, HuntStep) and hunt.template_id not in {t.id for t in self.templates()}:
            errors.append({"loc": ["data", "hunt", "template_id"], "msg": "unknown template"})
        sources = blocks.get("sources")
        if isinstance(sources, SourcesStep) and sources.disabled_seed_ids:
            known = {e.seed_id for e in self.seed.load()}
            if any(seed_id not in known for seed_id in sources.disabled_seed_ids):
                errors.append({"loc": ["data", "sources", "disabled_seed_ids"], "msg": "unknown seed source"})
        enable = blocks.get("enable")
        if isinstance(enable, EnableStep) and enable.enable_schedule and "schedule" not in blocks:
            errors.append({"loc": ["data", "enable"], "msg": "choose schedule times first"})
        return errors

    # ------------------------------------------------------------------ effective settings and the gate

    def _effective_settings(self, settings: Settings, blocks: dict[str, BaseModel]) -> Settings:
        """The settings as they will be once this request is applied (ack given, provider switched)."""
        privacy = blocks.get("privacy")
        ack = PRIVACY_VERSION if isinstance(privacy, PrivacyStep) and privacy.acknowledged else settings.privacy_ack_version
        ai = settings.ai
        step = blocks.get("ai")
        if isinstance(step, AiStep) and self._ai_changed(settings, step):
            ai = ai.model_copy(update={"status": "untested"})
        return settings.model_copy(update={"privacy_ack_version": ack, "ai": ai})

    @staticmethod
    def _ai_changed(settings: Settings, step: AiStep) -> bool:
        current = settings.ai
        return (step.provider, step.models, step.compatible_base_url, step.compatible_model) != (
            current.provider, current.models, current.compatible_base_url, current.compatible_model
        )

    def _check_enable_gate(self, blocks: dict[str, BaseModel], effective: Settings, profile: Profile) -> None:
        enable = blocks.get("enable")
        # Every save sends all answers, so a schedule that is already on comes back with each of them. Only switching it on is
        # gated: otherwise nobody with automatic runs could change the AI provider, or repair a key that stopped working.
        if isinstance(enable, EnableStep) and enable.enable_schedule and not self.schedule.enabled():
            blockers = schedule_blockers(effective, profile, self.facts.confirmed_count())
            if blockers:
                raise WizardBlocked(blockers)

    # ------------------------------------------------------------------ claims

    def _check_claims(
        self, completed: list[int], step: int, blocks: dict[str, BaseModel], effective: Settings, profile: Profile,
        stored: dict[str, Any],
    ) -> None:
        errors: Errors = []
        if completed and 0 not in completed:
            errors.append({"loc": ["completed_steps"], "msg": "step 0 (privacy) must be completed first"})
        for number in completed:
            reason = self._incomplete_reason(number, blocks, effective, profile, stored)
            if reason:
                errors.append({"loc": ["completed_steps", number], "msg": reason})
        limit = next((r for r in REQUIRED_STEPS if r not in completed), max(STEP_KEYS))
        if step > limit:
            errors.append({"loc": ["step"], "msg": "finish the earlier required steps first"})
        if step > 0 and effective.privacy_ack_version != PRIVACY_VERSION:
            errors.append({"loc": ["step"], "msg": "acknowledge the privacy notice first"})
        if errors:
            raise WizardInvalid(errors)

    def _incomplete_reason(
        self, number: int, blocks: dict[str, BaseModel], effective: Settings, profile: Profile, stored: dict[str, Any]
    ) -> str | None:
        key = STEP_KEYS.get(number)
        block = blocks.get(key) if key else None
        if block is None:
            return "no data saved for this step"
        if isinstance(block, PrivacyStep):
            return None if effective.privacy_ack_version == PRIVACY_VERSION else "privacy notice not acknowledged"
        if isinstance(block, AiStep):
            if block.provider != effective.ai.provider or effective.ai.status != "ok":
                return "the AI key test has not succeeded yet"
        elif isinstance(block, ApolloStep):
            if not block.skipped and not self._has_secret("apollo"):
                return "save an Apollo key or skip this step"
        elif isinstance(block, HuntStep):
            return self._hunt_reason(block, profile, stored)
        return None

    def _hunt_reason(self, block: HuntStep, profile: Profile, stored: dict[str, Any]) -> str | None:
        if not profile.target_titles or not profile.target_locations or profile.template_id != block.template_id:
            return "save target titles and locations for this job type first"
        if block.template_id == OTHER_ID and not (stored.get("proposal") and block.proposal_confirmed):
            return "review and confirm the proposed keywords first"
        return None

    # ------------------------------------------------------------------ side effects (after validation)

    def _apply(self, blocks: dict[str, BaseModel], current: Settings, effective: Settings) -> None:
        privacy = blocks.get("privacy")
        if isinstance(privacy, PrivacyStep) and current.privacy_ack_version != PRIVACY_VERSION:
            self.settings.update_section(
                "privacy", {"privacy_ack_version": PRIVACY_VERSION, "ack_at": self.clock.now().isoformat()}
            )
        ai = blocks.get("ai")
        if isinstance(ai, AiStep):
            patch = ai.model_dump(mode="json")
            if self._ai_changed(current, ai):
                patch["status"] = "untested"
            self.settings.update_section("ai", patch)
        apollo = blocks.get("apollo")
        if isinstance(apollo, ApolloStep):
            enabled = not apollo.skipped and self._has_secret("apollo")
            self.settings.update_section("apollo", {"enabled": enabled, "credits_per_run": apollo.credits_per_run})
        sources = blocks.get("sources")
        if isinstance(sources, SourcesStep):
            self.settings.update_section("sources_tiers", {t: getattr(sources.tiers, t) for t in RISKY_TIERS})
        enable, schedule = blocks.get("enable"), blocks.get("schedule")
        if isinstance(enable, EnableStep) and isinstance(schedule, ScheduleStep):
            self.schedule.apply(ScheduleUpdate(**schedule.model_dump(), enabled=enable.enable_schedule))

    def _merged_data(self, blocks: dict[str, BaseModel], stored: dict[str, Any]) -> dict[str, Any]:
        data = {key: block.model_dump(mode="json") for key, block in blocks.items()}
        data.update({key: stored[key] for key in SERVER_KEYS if key in stored})
        return data

    def _queue_proposal_if_needed(self, blocks: dict[str, BaseModel], effective: Settings, data: dict[str, Any], step: int) -> None:
        hunt = blocks.get("hunt")
        if not isinstance(hunt, HuntStep) or hunt.template_id != OTHER_ID or not hunt.other_description:
            return
        fingerprint = _digest(hunt.other_description)
        if data.get("proposal_for") == fingerprint and not self._may_ask_again(hunt, data, step):
            return
        self._require_outbound_allowed(effective)
        if effective.ai.status != "ok":
            raise WizardBlocked(["ai_key_not_ok"])
        task_id = self.tasks.enqueue(TaskKind.PROPOSE_TEMPLATE, {"description": hunt.other_description})
        data["tasks"] = {**data.get("tasks", {}), "propose_template": task_id}
        data["proposal_for"] = fingerprint

    def _may_ask_again(self, hunt: HuntStep, data: dict[str, Any], step: int) -> bool:
        """Same text again: only after a failed call, and only from the hunt step (every PUT re-sends all answers, so
        saving another step must not spend on the AI)."""
        if hunt.proposal_confirmed or step != STEP_BY_KEY["hunt"]:
            return False
        return self.tasks.status(data.get("tasks", {}).get("propose_template", 0)) == "failed"

    # ------------------------------------------------------------------ tasks

    def queue_ai_test(self) -> int:
        settings = self.settings.get()
        self._require_outbound_allowed(settings)
        provider = settings.ai.provider
        secret = AI_SECRET_FOR.get(provider)  # ollama needs none
        if provider == "openai_compatible" and not (settings.ai.compatible_base_url and settings.ai.compatible_model):
            raise WizardBlocked(["compatible_settings_missing"])
        if secret is not None and not self._has_secret(secret):
            raise WizardBlocked(["no_key_saved"])
        return self._queue("test_ai", TaskKind.TEST_AI_KEY, {"provider": provider}, settings)

    def queue_apollo_test(self) -> int:
        settings = self.settings.get()
        self._require_outbound_allowed(settings)
        if not self._has_secret("apollo"):
            raise WizardBlocked(["no_key_saved"])
        return self._queue("test_apollo", TaskKind.TEST_APOLLO, {}, settings)

    def _queue(self, name: str, kind: TaskKind, payload: dict[str, Any], settings: Settings) -> int:
        task_id = self.tasks.enqueue(kind, payload)
        data = dict(settings.wizard.data)
        data["tasks"] = {**data.get("tasks", {}), name: task_id}
        self.settings.update_section("wizard", {"data": data})
        return task_id

    @staticmethod
    def _require_outbound_allowed(settings: Settings) -> None:
        if settings.privacy_ack_version != PRIVACY_VERSION:
            raise WizardBlocked(["privacy_not_acknowledged"])

    def _has_secret(self, name: str) -> bool:
        return any(info.name == name for info in self.secrets.list_info())

    # ------------------------------------------------------------------ worker entry: propose_template result

    def store_proposal(self, raw: dict[str, Any]) -> None:
        """Called by the propose_template handler. The proposal is only stored for review, never applied."""
        try:
            proposal = ProposedTemplate.model_validate(raw)
        except ValidationError as exc:
            raise WizardInvalid(_safe_errors(exc, ["proposal"])) from None
        settings = self.settings.get()
        data = dict(settings.wizard.data)
        data["proposal"] = proposal.model_dump(mode="json")
        if isinstance(data.get("hunt"), dict):
            data["hunt"] = {**data["hunt"], "proposal_confirmed": False}
        self.settings.update_section("wizard", {"data": data})


__all__ = ["WizardBlocked", "WizardInvalid", "WizardService", "STEP_BY_KEY"]
