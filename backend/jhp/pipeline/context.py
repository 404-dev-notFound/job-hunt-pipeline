"""Ambient run context for ports that have no run parameter (Scorer, CvBuilder, Drafts, the LLM ledger)."""
from __future__ import annotations

from contextvars import ContextVar

# The run_steps.id of the step currently executing; WP4's router copies it into LLMRequest.run_step_id
# and ai_usage.run_step_id so spend is attributable to a step. None outside a pipeline step.
current_run_step_id: ContextVar[int | None] = ContextVar("jhp_current_run_step_id", default=None)
current_run_id: ContextVar[int | None] = ContextVar("jhp_current_run_id", default=None)
