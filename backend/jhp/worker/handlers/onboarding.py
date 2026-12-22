"""Task handlers owned by WP8 (auto-loaded by WP6's registry from this module's HANDLERS).

test_ai_key is WP4's handler and test_apollo is WP9's; WP8 only queues them. propose_template is WP8's.
Handlers receive the task payload and return the JSON result stored on the task; an LLMError propagates with its
code so the runner can record `error_code`. Wiring is supplied through jhp.onboarding.deps (WP11).
"""
from __future__ import annotations

from typing import Any

from contracts.models import TaskKind
from jhp.onboarding import deps
from jhp.onboarding.proposals import run_propose_template


async def propose_template(payload: dict[str, Any]) -> dict[str, bool]:
    return await run_propose_template(payload, service=deps.build_service(), llm=deps.build_llm())


HANDLERS = {TaskKind.PROPOSE_TEMPLATE: propose_template}
