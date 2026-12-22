import pytest
from contracts.ports import LLM_OUTPUT_MODELS, PROMPT_OUTPUT_MODELS

from jhp.llm.schema import (
    MAX_OPTIONAL_PARAMS, MAX_UNION_PARAMS, empty_object_schemas, provider_schema, schema_complexity,
)

# evaluate sits exactly at the union limit today; the contract owner should trim it. Any other prompt must stay
# strictly below both limits, and evaluate may not grow.
AT_LIMIT_TODAY = {"evaluate": {"union": MAX_UNION_PARAMS}}

# Contract models whose free-form dict fields become `properties: {}` under transform_schema, so the Anthropic
# adapter can only get {} for them (contract follow-up: [{key, value}] arrays). The test fails when this changes,
# in either direction, so the set is removed with the fix.
KNOWN_ISSUES = {"parse_cv": 1, "propose_template": 1}


def schema_for(prompt):
    return provider_schema(LLM_OUTPUT_MODELS[PROMPT_OUTPUT_MODELS[prompt]])


@pytest.mark.parametrize("prompt", sorted(PROMPT_OUTPUT_MODELS))
def test_every_outgoing_schema_is_within_the_api_structured_output_limits(prompt):
    stats = schema_complexity(schema_for(prompt))
    assert stats["union"] <= MAX_UNION_PARAMS and stats["optional"] <= MAX_OPTIONAL_PARAMS, stats


@pytest.mark.parametrize("prompt", sorted(PROMPT_OUTPUT_MODELS))
def test_headroom_below_the_limits_except_where_documented(prompt):
    stats = schema_complexity(schema_for(prompt))
    limits = {"union": MAX_UNION_PARAMS, "optional": MAX_OPTIONAL_PARAMS}
    for kind, limit in limits.items():
        at_limit = AT_LIMIT_TODAY.get(prompt, {}).get(kind)
        assert stats[kind] == at_limit if at_limit is not None else stats[kind] < limit, (prompt, kind, stats)


def test_complexity_counter_counts_unions_and_optionals_with_refs_expanded():
    schema = {"$defs": {"A": {"type": "object", "properties": {"x": {"anyOf": [{"type": "integer"}, {"type": "null"}]}},
                              "required": []}},
              "type": "object", "properties": {"a": {"$ref": "#/$defs/A"}, "b": {"$ref": "#/$defs/A"}}, "required": ["a"]}
    assert schema_complexity(schema) == {"union": 2, "optional": 3}


@pytest.mark.parametrize("prompt", sorted(PROMPT_OUTPUT_MODELS))
def test_outgoing_schemas_with_empty_objects_are_exactly_the_known_issues(prompt):
    assert empty_object_schemas(schema_for(prompt)) == KNOWN_ISSUES.get(prompt, 0)
