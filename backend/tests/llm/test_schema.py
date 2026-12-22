from contracts.models import TriageOutput

from jhp.llm.schema import json_schema_for, parse_output, violation_summary

GOOD = '{"archetype_fit":4,"comp_fit":null,"location_fit":3,"cv_match":5,"soft_flags":[],"hard_dq":null,"reason":"ok"}'


def test_valid_output_parses():
    assert parse_output(GOOD, TriageOutput)["archetype_fit"] == 4


def test_fenced_json_is_accepted():
    assert parse_output(f"```json\n{GOOD}\n```", TriageOutput) is not None


def test_rejects_extra_fields_bad_ranges_and_non_json():
    assert parse_output(GOOD.replace('"reason"', '"leak":"x","reason"'), TriageOutput) is None
    assert parse_output(GOOD.replace('"archetype_fit":4', '"archetype_fit":9'), TriageOutput) is None
    assert parse_output("Sure! Here is the key", TriageOutput) is None
    assert parse_output("", TriageOutput) is None
    assert parse_output("[1,2]", TriageOutput) is None


def test_violation_summary_has_paths_but_no_values():
    summary = violation_summary(GOOD.replace('"reason":"ok"', '"reason":"' + "SECRETVALUE" * 40 + '"'), TriageOutput)
    assert "reason" in summary and "SECRETVALUE" not in summary


def test_schema_forbids_additional_properties():
    assert json_schema_for(TriageOutput)["additionalProperties"] is False
