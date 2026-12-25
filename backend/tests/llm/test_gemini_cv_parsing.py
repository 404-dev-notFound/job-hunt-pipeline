"""parse_cv on Gemini, from the first run with a real key. What the API really answered (metadata only):

- HTTP 400 INVALID_ARGUMENT "The specified schema produces a constraint that has too many states for serving";
- HTTP 503 UNAVAILABLE (high demand) and, close to our own time limit, HTTP 504 DEADLINE_EXCEEDED.
"""
import asyncio
import json
import logging

import httpx
import pytest
from contracts.llm_outputs import ParsedCv
from contracts.models import Tier
from contracts.ports import LLM_OUTPUT_MODELS, LLMError, resolve_output_model

from jhp.cv.prompts import parse_request
from jhp.llm.catalog import load_catalog
from jhp.llm.providers.base import COMPLETE_BUDGET_S
from jhp.llm.providers.gemini import GeminiProvider, response_schema
from jhp.llm.schema import json_schema_for
from jhp.worker.loop import TASK_TIMEOUT_S
from tests.llm.helpers import CANARY_GEMINI, GOOD_TRIAGE, FakeSecrets, json_response, make_request

FLASH, LITE = "gemini-3.8-flash", "gemini-3.1-flash-lite"
MODELS = {Tier.TRIAGE: LITE, Tier.SCORE: FLASH, Tier.TAILOR: FLASH}
STATE_KEYWORDS = {"minItems", "maxItems", "minLength", "maxLength", "pattern"}
FACTS = {"facts": [{"kind": "skill", "data": [{"key": "skill", "value": "Python"}], "source_quote": "Python"}],
         "language": "en", "warnings": []}
USAGE = {"promptTokenCount": 2000, "candidatesTokenCount": 1000, "thoughtsTokenCount": 1000, "totalTokenCount": 4000}


def answer(body):
    return json_response({"candidates": [{"content": {"role": "model", "parts": [{"text": json.dumps(body)}]},
                                          "finishReason": "STOP", "index": 0}], "usageMetadata": USAGE}, lib=httpx)


def refuse(code, status):
    return json_response({"error": {"code": code, "status": status, "message": "provider text"}}, code, lib=httpx)


def keywords(node, inside_properties=False):
    if isinstance(node, list):
        return set().union(*(keywords(n) for n in node))
    if not isinstance(node, dict):
        return set()
    found = set() if inside_properties else set(node)
    return found.union(*(keywords(v, k == "properties" and not inside_properties) for k, v in node.items()))


class FakeGemini:
    """Answers per model, rejects a schema with counted arrays like the real API, and moves a fake clock."""

    def __init__(self, **by_model):
        self.now, self.sleeps, self.calls, self.bodies = 0.0, [], [], []
        self._answers = {FLASH: by_model.get("flash", []), LITE: by_model.get("lite", [])}
        self.transport = httpx.MockTransport(self._handle)

    def _handle(self, request):
        body = json.loads(request.content)
        model = str(request.url).split("/models/")[1].split(":")[0]
        limit = int(request.headers["X-Server-Timeout"])
        self.calls.append((model, limit))
        self.bodies.append(body)
        if "maxItems" in keywords(body["generationConfig"]["responseJsonSchema"]):
            return refuse(400, "INVALID_ARGUMENT")
        queue = self._answers[model]
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if item == "deadline":  # the server gives up a few seconds before the limit we send it
            self.now += limit - 8
            return refuse(504, "DEADLINE_EXCEEDED")
        seconds, response = item
        self.now += seconds
        return response

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds

    def complete(self, req):
        provider = GeminiProvider(models=MODELS, secrets=FakeSecrets({"ai:gemini": CANARY_GEMINI}), transport=self.transport,
                                  sleep=self.sleep, rng=lambda: 0.5, clock=lambda: self.now)
        return asyncio.run(provider.complete(req))


BUSY = (1, refuse(503, "UNAVAILABLE"))


def test_the_schema_gemini_gets_has_no_state_multiplying_keywords_and_keeps_them_as_hints():
    schema = response_schema(json_schema_for(ParsedCv))
    assert not keywords(schema) & STATE_KEYWORDS
    assert "at most 300 items" in schema["properties"]["facts"]["description"]
    datum = schema["properties"]["facts"]["items"]["properties"]["data"]["items"]
    assert "^[a-z][a-z0-9_]{0,39}$" in datum["properties"]["key"]["description"]


@pytest.mark.parametrize("name", sorted(LLM_OUTPUT_MODELS))
def test_every_output_model_is_sent_without_them(name):
    source = json_schema_for(resolve_output_model(name))
    assert not keywords(response_schema(source)) & STATE_KEYWORDS


def test_a_property_named_like_a_keyword_is_kept():
    schema = {"type": "object", "properties": {"pattern": {"type": "string", "maxLength": 5}}}
    assert response_schema(schema)["properties"]["pattern"] == {"type": "string", "description": "at most 5 characters"}


def test_the_dropped_limits_are_still_enforced_on_the_answer():
    bad = {"facts": [{**FACTS["facts"][0], "data": [{"key": "Not A Key", "value": "x"}]}]}
    api = FakeGemini(flash=[(1, answer(bad))])
    with pytest.raises(LLMError) as err:
        api.complete(parse_request("Python"))
    assert err.value.code == "bad_output" and len(api.calls) == 2  # the call and one repair


def test_a_cv_is_parsed_with_low_thinking_and_room_for_thoughts():
    api = FakeGemini(flash=[(5, answer(FACTS))])
    result = api.complete(parse_request("Python"))
    config = api.bodies[0]["generationConfig"]
    assert result.parsed["facts"][0]["source_quote"] == "Python" and result.model == FLASH
    assert config["thinkingConfig"] == {"thinking_level": "LOW"} and config["maxOutputTokens"] == 8000 + 4096


def test_an_overloaded_model_falls_back_to_the_catalog_model_and_says_so(caplog):
    api = FakeGemini(flash=[BUSY], lite=[(7, answer(FACTS))])
    with caplog.at_level(logging.WARNING, logger="jhp.llm"):
        result = api.complete(parse_request("Python"))
    assert [m for m, _ in api.calls] == [FLASH, FLASH, FLASH, LITE]
    assert result.model == LITE and f"from={FLASH} to={LITE}" in caplog.text
    assert result.est_cost_usd == pytest.approx((2000 * 0.25 + 2000 * 1.50) / 1_000_000)


def test_a_model_that_hangs_leaves_half_of_the_time_to_the_fallback():
    api = FakeGemini(flash=["deadline"], lite=[(7, answer(FACTS))])
    assert api.complete(parse_request("Python")).model == LITE
    assert [m for m, _ in api.calls] == [FLASH, LITE]
    assert api.calls[0][1] == 90 and api.now < 100


def test_when_every_model_hangs_the_call_ends_within_its_own_limit():
    api = FakeGemini(flash=["deadline"], lite=["deadline"])
    with pytest.raises(LLMError) as err:
        api.complete(parse_request("Python"))
    assert err.value.code == "overloaded" and api.now <= 180


def test_a_repair_stays_on_the_model_that_answered_and_both_answers_are_priced():
    api = FakeGemini(flash=[(1, answer({"facts": []})), BUSY], lite=[(1, answer(FACTS))])
    result = api.complete(parse_request("Python"))
    lite, flash = (2000 * 0.25 + 2000 * 1.50) / 1e6, (2000 * 1.50 + 2000 * 7.50) / 1e6
    assert result.model == LITE and result.est_cost_usd == pytest.approx(lite + flash)

    api = FakeGemini(flash=[BUSY], lite=[(1, answer({"facts": []})), (1, answer(FACTS))])
    api.complete(parse_request("Python"))
    assert [m for m, _ in api.calls] == [FLASH, FLASH, FLASH, LITE, LITE]


def test_the_call_and_its_repair_end_before_the_worker_cancels_the_task():
    assert COMPLETE_BUDGET_S < TASK_TIMEOUT_S
    api = FakeGemini(flash=[(85, answer({"facts": []})), "deadline"], lite=["deadline"])
    with pytest.raises(LLMError):
        api.complete(parse_request("Python"))
    assert api.now <= COMPLETE_BUDGET_S


def test_other_prompts_have_no_fallback_and_one_shared_time_limit():
    api = FakeGemini(flash=["deadline"], lite=[(1, answer(GOOD_TRIAGE))])
    with pytest.raises(LLMError) as err:
        api.complete(make_request(tier=Tier.SCORE, timeout_s=120))
    assert err.value.code == "overloaded" and [m for m, _ in api.calls] == [FLASH] and api.now <= 120


def test_overloaded_waits_longer_between_attempts_than_other_errors():
    api = FakeGemini(flash=[BUSY], lite=[BUSY])
    with pytest.raises(LLMError):
        api.complete(make_request(tier=Tier.SCORE))
    assert api.sleeps == [2.0, 4.0]


def test_a_rejected_request_is_named_in_the_log_without_provider_text(caplog):
    api = FakeGemini(flash=[(1, refuse(400, "INVALID_ARGUMENT"))])
    with caplog.at_level(logging.WARNING, logger="jhp.llm"), pytest.raises(LLMError) as err:
        api.complete(parse_request("Python"))
    assert err.value.code == "bad_output" and len(api.calls) == 1
    assert "rejected the request as invalid" in caplog.text and "provider text" not in caplog.text


def test_the_fallback_is_catalog_data_of_the_same_provider():
    catalog = load_catalog()
    assert catalog.overload_fallback("gemini", "parse_cv") == LITE and catalog.provider_of(LITE) == "gemini"
    assert catalog.overload_fallback("gemini", "evaluate") is None and catalog.overload_fallback("anthropic", "parse_cv") is None
