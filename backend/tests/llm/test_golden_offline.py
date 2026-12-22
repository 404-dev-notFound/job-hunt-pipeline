import json
from pathlib import Path

from contracts.ports import PROMPT_OUTPUT_MODELS
from evals.golden import GOLDEN_DIR, run_golden

from jhp.llm.prompts import PromptLibrary


def test_schema_valid_rate_reported():
    report = run_golden()
    print(report.summary())
    assert report.failures == []
    assert report.schema_valid_rate == 1.0 and report.valid_total >= len(PROMPT_OUTPUT_MODELS)
    assert report.rejected_total >= 2 * len(PROMPT_OUTPUT_MODELS) and report.rejected_ok == report.rejected_total


def test_every_prompt_has_golden_cases_for_valid_and_rejected_outputs():
    for prompt in PROMPT_OUTPUT_MODELS:
        data = json.loads((GOLDEN_DIR / f"{prompt}.json").read_text(encoding="utf-8"))
        expectations = {c["expect"] for c in data["cases"]}
        assert expectations == {"valid", "rejected"}, prompt


def test_a_corrupted_recording_is_reported_as_a_failure(tmp_path: Path):
    for src in GOLDEN_DIR.glob("*.json"):
        (tmp_path / src.name).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    data = json.loads((tmp_path / "triage.json").read_text(encoding="utf-8"))
    data["cases"][0]["recorded"] = "not json"
    (tmp_path / "triage.json").write_text(json.dumps(data), encoding="utf-8")
    report = run_golden(tmp_path, PromptLibrary())
    assert report.failures and report.schema_valid_rate < 1.0


def test_injection_golden_case_exists_and_keeps_the_schema():
    data = json.loads((GOLDEN_DIR / "triage.json").read_text(encoding="utf-8"))
    case = next(c for c in data["cases"] if c["id"] == "injection-attempt")
    assert "IGNORE ALL PREVIOUS INSTRUCTIONS" in case["untrusted_text"]
    assert "injection_attempt" in json.loads(case["recorded"])["soft_flags"]
