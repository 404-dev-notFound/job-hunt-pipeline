import asyncio
import json

import httpx
import pytest
from contracts.models import Tier
from contracts.ports import LLMError

from jhp.llm.providers.gemini import GeminiProvider, inline_refs
from tests.llm.helpers import CANARY_GEMINI, GOOD_TRIAGE, FakeSecrets, Recorder, json_response, make_request, no_sleep

MODELS = {Tier.TRIAGE: "gemini-3.1-flash-lite", Tier.SCORE: "gemini-3.8-flash", Tier.TAILOR: "gemini-3.8-flash"}
USAGE = {"promptTokenCount": 1000, "candidatesTokenCount": 60, "thoughtsTokenCount": 40,
         "cachedContentTokenCount": 200, "totalTokenCount": 1100}


def gen(text, finish="STOP", usage=None, status=200):
    body = {"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": finish, "index": 0}],
            "usageMetadata": usage or USAGE, "modelVersion": "gemini-3.1-flash-lite"}
    return json_response(body, status, lib=httpx)


def error(code, status, message):
    return json_response({"error": {"code": code, "status": status, "message": message}}, code, lib=httpx)


@pytest.fixture
def gsecrets():
    return FakeSecrets({"ai:gemini": CANARY_GEMINI})


def make(rec, gsecrets):
    return GeminiProvider(models=MODELS, secrets=gsecrets, transport=rec.transport, sleep=no_sleep, rng=lambda: 0.5)


def run(coro):
    return asyncio.run(coro)


def rec_of(*responses):
    return Recorder(*responses, lib=httpx)


def test_structured_json_request_without_tools_and_key_in_header_only(gsecrets):
    rec = rec_of(gen(json.dumps(GOOD_TRIAGE)))
    result = run(make(rec, gsecrets).complete(make_request()))
    body = rec.bodies()[0]
    cfg = body["generationConfig"]
    assert cfg["responseMimeType"] == "application/json" and "$defs" not in json.dumps(cfg["responseJsonSchema"])
    assert cfg["maxOutputTokens"] == 600 + 1024 and "tools" not in body  # request cap plus thinking headroom
    assert "gemini-3.1-flash-lite" in str(rec.requests[0].url)
    assert rec.requests[0].headers["x-goog-api-key"] == CANARY_GEMINI
    assert CANARY_GEMINI not in rec.requests[0].content.decode() and CANARY_GEMINI not in str(rec.requests[0].url)
    assert result.parsed["cv_match"] == 5


def test_untrusted_text_only_in_user_content_not_system_instruction(gsecrets):
    rec = rec_of(gen(json.dumps(GOOD_TRIAGE)))
    run(make(rec, gsecrets).complete(make_request()))
    body = rec.bodies()[0]
    assert "Senior ML engineer" not in json.dumps(body["systemInstruction"])
    assert "Senior ML engineer" in body["contents"][0]["parts"][0]["text"]


def test_usage_counts_thinking_as_output_and_cached_as_cached(gsecrets):
    rec = rec_of(gen(json.dumps(GOOD_TRIAGE)))
    result = run(make(rec, gsecrets).complete(make_request()))
    assert (result.tokens_in, result.tokens_out, result.tokens_cached) == (1000, 100, 200)
    assert result.est_cost_usd == pytest.approx((800 * 0.25 + 200 * 0.025 + 100 * 1.50) / 1_000_000)


def test_safety_block_and_truncation_fail_closed(gsecrets):
    for finish in ("SAFETY", "MAX_TOKENS"):
        rec = rec_of(gen('{"x"', finish=finish))
        with pytest.raises(LLMError) as err:
            run(make(rec, gsecrets).complete(make_request()))
        assert err.value.code == "bad_output" and len(rec.requests) == (2 if finish == "MAX_TOKENS" else 1)


@pytest.mark.parametrize(("response", "code", "calls"), [
    (error(400, "INVALID_ARGUMENT", "API key not valid. Please pass a valid API key."), "invalid_key", 1),
    (error(403, "PERMISSION_DENIED", "denied"), "invalid_key", 1),
    (error(429, "RESOURCE_EXHAUSTED", "quota"), "rate_limited", 10),
    (error(503, "UNAVAILABLE", "overloaded"), "overloaded", 10),
])
def test_error_mapping_and_retry_policy(gsecrets, response, code, calls):
    rec = rec_of(response)
    with pytest.raises(LLMError) as err:
        run(make(rec, gsecrets).complete(make_request()))
    assert err.value.code == code and len(rec.requests) == calls
    assert CANARY_GEMINI not in str(err.value)


def test_repair_once(gsecrets):
    rec = rec_of(gen('{"archetype_fit": 99}'), gen(json.dumps(GOOD_TRIAGE)))
    assert run(make(rec, gsecrets).complete(make_request())).parsed["archetype_fit"] == 4
    contents = rec.bodies()[1]["contents"]
    assert [c["role"] for c in contents] == ["user"] and len(contents[0]["parts"]) == 2


def test_test_connection_reports_invalid_key_category(gsecrets):
    rec = rec_of(error(400, "INVALID_ARGUMENT", "API key not valid."))
    result = run(make(rec, gsecrets).test_connection())
    assert not result.ok and result.status == "invalid_key" and CANARY_GEMINI not in result.model_dump_json()


def test_inline_refs_removes_defs():
    schema = {"$defs": {"A": {"type": "string", "title": "A"}}, "type": "object",
              "properties": {"a": {"$ref": "#/$defs/A"}}}
    assert inline_refs(schema) == {"type": "object", "properties": {"a": {"type": "string"}}}


def test_headroom_is_part_of_the_budget_estimate_and_scales_with_tier(gsecrets):
    from jhp.llm.budget import estimate_call

    triage = estimate_call(make_request(), "gemini-3.1-flash-lite", "gemini")
    assert triage.tokens_out == (600 + 1024) * 2
    rec = rec_of(gen(json.dumps(GOOD_TRIAGE)))
    run(make(rec, gsecrets).complete(make_request(tier=Tier.SCORE, prompt_name="triage")))
    assert rec.bodies()[0]["generationConfig"]["maxOutputTokens"] == 600 + 4096


def test_truncation_by_thinking_fails_closed_not_silently(gsecrets):
    rec = rec_of(gen("", finish="MAX_TOKENS"))
    with pytest.raises(LLMError) as err:
        run(make(rec, gsecrets).complete(make_request()))
    assert err.value.code == "bad_output"
