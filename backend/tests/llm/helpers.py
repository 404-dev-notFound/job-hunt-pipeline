"""Shared test doubles for the LLM package: recorded HTTP responses, fake secret store, request builders."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx2
from contracts.models import SecretInfo, SecretName, SecretStatus, Tier
from contracts.ports import LLMRequest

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
