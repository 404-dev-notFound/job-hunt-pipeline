"""parse_cv on Gemini, from the first run with a real key. What the API really answered (metadata only):

- HTTP 400 INVALID_ARGUMENT "The specified schema produces a constraint that has too many states for serving";
- HTTP 503 UNAVAILABLE (high demand) and, close to our own time limit, HTTP 504 DEADLINE_EXCEEDED.
"""
import logging

import httpx
import pytest
from contracts.models import Tier
from contracts.ports import LLM_OUTPUT_MODELS, LLMError, resolve_output_model

from jhp.cv.prompts import parse_request
from jhp.llm.catalog import load_catalog
from jhp.llm.errors import stored_code
from jhp.llm.prompts import SPECS
from jhp.llm.providers.gemini import response_schema, thinking_level
from jhp.llm.schema import json_schema_for
from tests.llm.fake_gemini import FACTS, LITE, FakeGemini, answer, keywords, refuse
from tests.llm.helpers import json_response, make_request

STATE_KEYWORDS = {"minItems", "maxItems", "minLength", "maxLength", "pattern"}


@pytest.mark.parametrize("name", sorted(LLM_OUTPUT_MODELS))
def test_every_output_model_is_sent_without_them(name):
    source = json_schema_for(resolve_output_model(name))
    assert not keywords(response_schema(source)) & STATE_KEYWORDS


def test_a_property_named_like_a_keyword_is_kept():
    schema = {"type": "object", "properties": {"pattern": {"type": "string", "maxLength": 5}}}
    assert response_schema(schema)["properties"]["pattern"] == {"type": "string"}


def test_the_dropped_limits_are_still_enforced_on_the_answer():
    bad = {"facts": [{**FACTS["facts"][0], "data": [{"key": "Not A Key", "value": "x"}]}]}
    api = FakeGemini(lite=[(1, answer(bad))])
    with pytest.raises(LLMError) as err:
        api.complete(parse_request("Python"))
    assert err.value.code == "bad_output" and len(api.calls) == 2  # the call and one repair


def test_a_cv_is_parsed_with_the_least_thinking_and_room_for_thoughts():
    api = FakeGemini(lite=[(5, answer(FACTS))])
    result = api.complete(parse_request("Python"))
    config = api.bodies[0]["generationConfig"]
    assert result.parsed["facts"][0]["source_quote"] == "Python" and result.model == LITE
    assert config["thinkingConfig"] == {"thinking_level": "MINIMAL"} and config["maxOutputTokens"] == 8000 + 4096


def test_a_rejected_request_is_named_in_the_log_without_provider_text(caplog):
    api = FakeGemini(lite=[(1, refuse(400, "INVALID_ARGUMENT"))])
    with caplog.at_level(logging.WARNING, logger="jhp.llm"), pytest.raises(LLMError) as err:
        api.complete(parse_request("Python"))
    assert err.value.code == "bad_output" and len(api.calls) == 1
    assert "rejected the request as invalid" in caplog.text and "provider text" not in caplog.text


@pytest.mark.parametrize(("status", "message", "logged"), [
    (400, "The specified schema produces a constraint that has too many states for serving. " + "x" * 200, True),
    (400, "Request contains an invalid argument near: Jane Doe, jane@example.com", False),  # may echo the request
    (404, "models/gone is not found", False),
])
def test_a_request_the_provider_rejects_has_its_own_stored_code_and_is_loud(status, message, logged, caplog):
    body = {"error": {"code": status, "status": "INVALID_ARGUMENT", "message": message}}
    api = FakeGemini(lite=[(1, json_response(body, status, lib=httpx))])
    with caplog.at_level(logging.WARNING, logger="jhp.llm"), pytest.raises(LLMError) as err:
        api.complete(make_request())
    assert err.value.code == "bad_output" and stored_code(err.value) == "provider_rejected" and len(api.calls) == 1
    assert [r.levelname for r in caplog.records][0] == "ERROR" and f"http={status}" in caplog.text
    assert (message[:160] in caplog.text) is logged and message not in caplog.text


@pytest.mark.parametrize(("name", "level"), [("answers", "LOW"), ("outreach", "LOW"), ("cover", "LOW"), ("tailor", "LOW"),
                                           ("propose_template", "LOW"), ("evaluate", "MEDIUM")])
def test_only_the_evaluation_thinks_harder(name, level):
    req = parse_request("x").model_copy(update={"prompt_name": name, "tier": Tier.TAILOR})
    assert thinking_level(req, "gemini-3.8-flash") == thinking_level(req, "gemini-3.1-flash-lite") == level


@pytest.mark.parametrize("model", ["gemini-3.8-flash", "gemini-3.1-flash-lite"])
def test_no_prompt_asks_a_model_for_a_thinking_level_it_does_not_have(model):
    levels = load_catalog().thinking_levels(model)
    assert ("MINIMAL" in levels) is (model != "gemini-3.8-flash")
    for name in SPECS:
        assert thinking_level(parse_request("x").model_copy(update={"prompt_name": name}), model) in levels


def test_an_answer_cut_off_by_thinking_is_asked_for_once_more_with_the_least_of_it():
    """Seen with the real API: 11,612 tokens of thoughts, 469 of answer, finishReason MAX_TOKENS."""
    cut = json_response({"candidates": [{"content": {"role": "model", "parts": [{"text": '{"facts": ['}]}, "finishReason": "MAX_TOKENS",
                                         "index": 0}], "usageMetadata": {"promptTokenCount": 2042, "candidatesTokenCount": 469,
                                                                         "thoughtsTokenCount": 11612}}, lib=httpx)
    api = FakeGemini(lite=[(20, cut), (5, answer(FACTS))])
    req = parse_request("Python").model_copy(update={"prompt_name": "propose_template_x"})
    result = api.complete(req)
    assert [b["generationConfig"]["thinkingConfig"]["thinking_level"] for b in api.bodies] == ["LOW", "MINIMAL"]
    assert result.model == LITE and result.tokens_out == 469 + 11612 + 2000
    with pytest.raises(LLMError) as err:
        FakeGemini(lite=[(20, cut)]).complete(req)
    assert err.value.code == "bad_output"


def test_an_unusable_answer_keeps_its_code():
    assert stored_code(LLMError("bad_output")) == "bad_output"


def test_every_model_the_catalog_names_for_gemini_is_a_priced_gemini_model():
    catalog = load_catalog()
    for model in (*catalog.fallback_models("gemini"), *catalog.default_models("gemini").values()):
        assert catalog.provider_of(model) == "gemini"
