"""Offline golden harness: recorded model replies for every prompt go through the real validation path.

Run: python -m evals.golden        (from backend/). No network, no key. Prints the schema-valid rate.
A case is `valid` (the recording must parse into the contract model) or `rejected` (it must fail closed with
bad_output: invalid JSON, extra fields, secret-looking text).
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from pathlib import Path

from contracts.models import DEFAULT_MODELS
from contracts.ports import LLMError

from jhp.llm.prompts import PromptLibrary
from jhp.llm.recorded import RecordedProvider, recording_key

GOLDEN_DIR = Path(__file__).with_name("golden")


@dataclass
class GoldenReport:
    valid_total: int = 0
    valid_passed: int = 0
    rejected_total: int = 0
    rejected_ok: int = 0
    failures: list[str] = field(default_factory=list)

    @property
    def schema_valid_rate(self) -> float:
        return self.valid_passed / self.valid_total if self.valid_total else 0.0

    def summary(self) -> str:
        return (f"golden: schema-valid {self.valid_passed}/{self.valid_total} ({self.schema_valid_rate:.0%}); "
                f"fail-closed {self.rejected_ok}/{self.rejected_total}; failures: {len(self.failures)}")


async def _run_case(library: PromptLibrary, prompt: str, case: dict, report: GoldenReport) -> None:
    request = library.build_request(prompt, untrusted_text=case["untrusted_text"])
    key = recording_key(prompt, case["untrusted_text"])
    provider = RecordedProvider({key: case["recorded"]}, models=dict(DEFAULT_MODELS))
    expect, label = case["expect"], f"{prompt}/{case['id']}"
    try:
        await provider.complete(request)
        outcome = "valid"
    except LLMError as exc:
        outcome = "rejected" if exc.code == "bad_output" else f"error:{exc.code}"
    if expect == "valid":
        report.valid_total += 1
        report.valid_passed += outcome == "valid"
    else:
        report.rejected_total += 1
        report.rejected_ok += outcome == "rejected"
    if outcome != expect:
        report.failures.append(f"{label}: expected {expect}, got {outcome}")


def run_golden(directory: Path = GOLDEN_DIR, library: PromptLibrary | None = None) -> GoldenReport:
    library = library or PromptLibrary()
    report = GoldenReport()

    async def go() -> None:
        for path in sorted(directory.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            for case in data["cases"]:
                await _run_case(library, data["prompt"], case, report)

    asyncio.run(go())
    return report


if __name__ == "__main__":
    result = run_golden()
    print(result.summary())
    raise SystemExit(1 if result.failures else 0)
