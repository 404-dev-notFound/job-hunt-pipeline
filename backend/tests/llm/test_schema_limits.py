import pytest
from contracts.ports import LLM_OUTPUT_MODELS, PROMPT_OUTPUT_MODELS

from jhp.llm.schema import (
    MAX_OPTIONAL_PARAMS, MAX_UNION_PARAMS, empty_object_schemas, provider_schema, schema_complexity,
)

# evaluate sits exactly at the union limit today; the contract owner should trim it. Any other prompt must stay
# strictly below both limits, and evaluate may not grow.
AT_LIMIT_TODAY = {"evaluate": {"union": MAX_UNION_PARAMS}}

# No outgoing schema may contain an object without declared properties: under the Anthropic transform the model
# could then only return {} for it (this was ParsedFact.data and ProposedTemplate.rubric_weights, now [{key, value}]).
KNOWN_ISSUES: dict[str, int] = {}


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
def test_outgoing_schemas_have_no_empty_objects(prompt):
    assert KNOWN_ISSUES == {}
    assert empty_object_schemas(schema_for(prompt)) == 0
