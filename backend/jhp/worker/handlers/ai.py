"""test_ai_key task handler (WP4). Dependencies are bound once by jhp/wiring.py through configure()."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from contracts.models import TaskKind
from contracts.ports import Clock, SecretStore, SettingsRepo

from jhp.llm.keytest import ProviderFactory, TestAiKeyPayload, run_key_test
from jhp.llm.prompts import PromptLibrary


@dataclass(frozen=True)
class AiHandlerDeps:
    factory: ProviderFactory
    secrets: SecretStore
    settings: SettingsRepo
    clock: Clock
    library: PromptLibrary | None = None


_deps: AiHandlerDeps | None = None


def configure(deps: AiHandlerDeps | None) -> None:
    global _deps
    _deps = deps


def handle_test_ai_key(payload: dict[str, Any]) -> dict[str, Any]:
    """Validates the payload (no key field exists), runs the test, returns the outcome for tasks.result."""
    if _deps is None:
        raise RuntimeError("the AI task handlers are not wired")
    request = TestAiKeyPayload.model_validate(payload)
    outcome = asyncio.run(run_key_test(request, factory=_deps.factory, secrets=_deps.secrets, settings=_deps.settings,
                                       clock=_deps.clock, library=_deps.library))
    return outcome.model_dump(mode="json")


HANDLERS = {TaskKind.TEST_AI_KEY: handle_test_ai_key}
