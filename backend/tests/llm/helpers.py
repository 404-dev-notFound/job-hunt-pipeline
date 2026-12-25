"""Shared test doubles for the LLM package: recorded HTTP responses, fake secret store, request builders."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx2
from contracts import tables
from contracts.models import AiSettings, SecretInfo, SecretName, SecretStatus, Settings, Tier
from contracts.ports import LLMError, LLMRequest, LLMResult

from jhp.llm.budget import BudgetGuard
from jhp.llm.spend import Spender

FIXTURES = Path(__file__).parent / "fixtures"
CANARY_KEY = "sk-ant-api03-CANARY0123456789ABCDEFGHIJKLMNOPQRSTUV"
CANARY_GEMINI = "gemini-canary-key-0123456789abcdefghijklmnop"
TRIAGE_MODEL = "claude-haiku-5-5"
GOOD_TRIAGE = {"archetype_fit": 4, "comp_fit": None, "location_fit": 3, "cv_match": 5,
               "soft_flags": [], "hard_dq": None, "reason": "Strong fit for the target role family."}
TRIAGE_OUTPUT = "contracts.models.TriageOutput"


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def anthropic_message(text: str, *, stop: str = "end_turn", usage: dict[str, int] | None = None,
                      model: str = TRIAGE_MODEL) -> dict[str, Any]:
    return {"id": "msg_test", "type": "message", "role": "assistant", "model": model,
            "content": [{"type": "text", "text": text}], "stop_reason": stop, "stop_sequence": None,
            "usage": usage or {"input_tokens": 1200, "output_tokens": 80,
                               "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}}


def json_response(body: dict[str, Any], status: int = 200, headers: dict[str, str] | None = None,
                  lib: Any = httpx2) -> Any:
    return lib.Response(status, json=body, headers=headers)


class Recorder:
    """An httpx MockTransport that records every request and replays queued responses (the last repeats)."""

    def __init__(self, *responses: Any, lib: Any = httpx2) -> None:
        self.requests: list[Any] = []
        self._queue = list(responses)
        self.transport = lib.MockTransport(self._handle)

    def _handle(self, request: Any) -> Any:
        request.read()
        self.requests.append(request)
        item = self._queue.pop(0) if len(self._queue) > 1 else self._queue[0]
        if isinstance(item, Exception):
            raise item
        return item

    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(r.content) for r in self.requests if r.content]

    def raw(self) -> str:
        return "\n".join(f"{r.url}\n{dict(r.headers)}\n{r.content.decode('utf-8', 'replace')}" for r in self.requests)


class FakeSecrets:
    def __init__(self, values: dict[str, str] | None = None) -> None:
        self.values = dict(values or {})
        self.statuses: list[tuple[str, str, str | None]] = []

    def put(self, name: SecretName, plaintext: str) -> None:
        self.values[name] = plaintext

    def get(self, name: SecretName) -> str | None:
        return self.values.get(name)

    def delete(self, name: SecretName) -> None:
        self.values.pop(name, None)

    def set_status(self, name: SecretName, status: SecretStatus, tested_at: datetime, error_code: str | None = None) -> None:
        self.statuses.append((name, status, error_code))

    def list_info(self) -> list[SecretInfo]:
        return []


class RecordingEgress:
    def __init__(self) -> None:
        self.rows: list[tuple[str, str, str, int | None]] = []

    def record(self, host: str, purpose: str, status: str, nbytes: int | None) -> None:
        self.rows.append((host, purpose, status, nbytes))


def make_request(**over: Any) -> LLMRequest:
    fields: dict[str, Any] = dict(
        tier=Tier.TRIAGE, prompt_name="triage", prompt_version="triage-v1", system="You triage job postings.",
        prefix_blocks=["Rubric and confirmed profile."], untrusted_text="Senior ML engineer, Dubai, remote ok.",
        output_model=TRIAGE_OUTPUT, max_output_tokens=600, timeout_s=30, run_step_id=7,
    )
    fields.update(over)
    return LLMRequest(**fields)


async def no_sleep(_: float) -> None:
    return None


# --------------------------------------------------------------------------- router-level doubles


class FixedClock:
    def __init__(self, now: datetime | None = None) -> None:
        self.current = now or datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc)

    def now(self) -> datetime:
        return self.current


class FakeSettings:
    def __init__(self, ai: dict[str, Any] | None = None) -> None:
        self.settings = Settings(ai=AiSettings(**(ai or {})))
        self.updates: list[tuple[str, dict[str, Any]]] = []

    def get(self) -> Settings:
        return self.settings

    def update_section(self, section: str, patch: dict[str, Any]) -> Settings:
        self.updates.append((section, dict(patch)))
        if section == "ai":
            merged = self.settings.ai.model_dump() | patch
            self.settings = self.settings.model_copy(update={"ai": AiSettings(**merged)})
        return self.settings


class FakeProvider:
    """Scripted LLMProvider: yields queued LLMResult values or raises queued LLMErrors."""

    id = "fake"

    def __init__(self, *script: Any) -> None:
        self.script = list(script)
        self.requests: list[LLMRequest] = []

    async def complete(self, req: LLMRequest) -> LLMResult:
        self.requests.append(req)
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, LLMError):
            raise item
        return item

    async def test_connection(self):
        raise NotImplementedError


def triage_result(cost: float = 0.001, tokens_in: int = 1000, tokens_out: int = 100, model: str = TRIAGE_MODEL) -> LLMResult:
    return LLMResult(parsed=dict(GOOD_TRIAGE), model=model, tokens_in=tokens_in, tokens_out=tokens_out,
                     tokens_cached=0, est_cost_usd=cost)


class MemoryLedger:
    """What the Spender and the budget guard need of UsageLedger, without a database (nothing spent so far)."""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def record(self, **row: Any) -> None:
        self.rows.append(row)

    def calls_today(self, provider: str) -> int:
        return 0

    def today(self) -> tuple[float, int]:
        return 0.0, 0

    def month(self) -> tuple[float, int]:
        return 0.0, 0

    def run(self, run_id: int) -> tuple[float, int]:
        return 0.0, 0


def memory_spender() -> Spender:
    ledger = MemoryLedger()
    return Spender(ledger, BudgetGuard(ledger))


def usage_rows(engine) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        return [dict(r._mapping) for r in conn.execute(tables.ai_usage.select())]
