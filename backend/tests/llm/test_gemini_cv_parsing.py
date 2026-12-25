"""parse_cv on Gemini, from the first run with a real key. What the API really answered (metadata only):

- HTTP 400 INVALID_ARGUMENT "The specified schema produces a constraint that has too many states for serving";
- HTTP 503 UNAVAILABLE (high demand) and, close to our own time limit, HTTP 504 DEADLINE_EXCEEDED.
"""
import asyncio
import json
import logging

import httpx
import pytest
from contracts.models import DEFAULT_MODELS, Tier
from contracts.ports import LLM_OUTPUT_MODELS, LLMError, resolve_output_model

from jhp.cv.prompts import parse_request
from jhp.llm.budget import estimate_call
from jhp.llm.catalog import load_catalog, model_for_tier
from jhp.llm.errors import stored_code
from jhp.llm.prompts import SPECS
from jhp.llm.providers.base import COMPLETE_BUDGET_S
from jhp.llm.providers.gemini import GeminiProvider, response_schema, thinking_level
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


@pytest.mark.parametrize("name", sorted(LLM_OUTPUT_MODELS))
def test_every_output_model_is_sent_without_them(name):
    source = json_schema_for(resolve_output_model(name))
    assert not keywords(response_schema(source)) & STATE_KEYWORDS


def test_a_property_named_like_a_keyword_is_kept():
    schema = {"type": "object", "properties": {"pattern": {"type": "string", "maxLength": 5}}}
    assert response_schema(schema)["properties"]["pattern"] == {"type": "string"}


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


def test_a_model_that_hangs_is_given_up_early_enough_for_the_fallback():
    api = FakeGemini(flash=["deadline"], lite=[(7, answer(FACTS))])
    assert api.complete(parse_request("Python")).model == LITE
    assert [m for m, _ in api.calls] == [FLASH, LITE]
    assert api.calls[0][1] == 60 and api.now < 70


def test_when_every_model_hangs_the_call_ends_within_its_own_limit():
    api = FakeGemini(flash=["deadline"], lite=["deadline"])
    with pytest.raises(LLMError) as err:
        api.complete(parse_request("Python"))
    assert err.value.code == "overloaded" and api.now <= 180


def test_a_fallback_that_hangs_once_is_tried_again():
    """Seen with the real API: the same small model answered one call in 7 s and let another run into our 170 s limit."""
    api = FakeGemini(flash=[BUSY], lite=["deadline", (7, answer(FACTS))])
    assert api.complete(parse_request("Python")).model == LITE
    assert [m for m, _ in api.calls][-2:] == [LITE, LITE] and max(limit for _, limit in api.calls) == 60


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


@pytest.mark.parametrize("timeout_s", sorted({spec.timeout_s for spec in SPECS.values()}))
def test_every_prompt_leaves_time_for_the_fallback_whatever_its_limit(timeout_s):
    api = FakeGemini(flash=["deadline"], lite=[(11, answer(GOOD_TRIAGE))])
    result = api.complete(make_request(tier=Tier.SCORE, timeout_s=timeout_s))
    assert result.model == LITE and api.now <= timeout_s


@pytest.mark.parametrize("timeout_s", sorted({spec.timeout_s for spec in SPECS.values()}))
def test_the_default_model_is_tried_again_after_it_hung(timeout_s):
    """With the default models the fallback is the model itself: a hang must still not use up the whole limit."""
    api = FakeGemini(lite=["deadline", (11, answer(GOOD_TRIAGE))])
    assert api.complete(make_request(tier=Tier.TRIAGE, timeout_s=timeout_s)).model == LITE
    assert len(api.calls) == 2 and api.now <= timeout_s


def test_a_call_that_only_hangs_ends_within_its_limit():
    api = FakeGemini(lite=["deadline"])
    with pytest.raises(LLMError):
        api.complete(make_request(tier=Tier.TRIAGE, timeout_s=120))
    assert api.now <= 120


def test_a_fallback_and_repair_chain_costs_no_more_than_was_reserved():
    api = FakeGemini(flash=[(1, answer({"facts": []})), "deadline"], lite=[(1, answer(FACTS))])
    req = parse_request("Python")
    assert api.complete(req).est_cost_usd <= estimate_call(req, FLASH, "gemini").usd


def test_overloaded_waits_longer_between_attempts_than_other_errors():
    api = FakeGemini(lite=[BUSY])
    with pytest.raises(LLMError):
        api.complete(make_request(tier=Tier.TRIAGE))
    assert api.sleeps == [2.0, 4.0]


def test_a_rejected_request_is_named_in_the_log_without_provider_text(caplog):
    api = FakeGemini(flash=[(1, refuse(400, "INVALID_ARGUMENT"))])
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


@pytest.mark.parametrize(("name", "level"), [("answers", "LOW"), ("outreach", "LOW"), ("cover", "LOW"), ("tailor", "MEDIUM")])
def test_drafting_needs_little_thinking(name, level):
    req = parse_request("x").model_copy(update={"prompt_name": name, "tier": Tier.TAILOR})
    assert thinking_level(req) == level


def test_an_unusable_answer_keeps_its_code():
    assert stored_code(LLMError("bad_output")) == "bad_output"


def test_the_fallback_is_catalog_data_of_the_same_provider():
    catalog = load_catalog()
    assert catalog.overload_fallback("gemini") == LITE and catalog.provider_of(LITE) == "gemini"
    assert catalog.overload_fallback("anthropic") is None


def test_gemini_uses_the_small_model_for_every_tier_and_the_larger_one_only_when_chosen():
    chosen = {Tier.SCORE: FLASH, Tier.TAILOR: FLASH}
    assert {model_for_tier(t, dict(DEFAULT_MODELS), False, "gemini") for t in Tier} == {LITE}
    assert [model_for_tier(t, chosen, False, "gemini") for t in (Tier.TRIAGE, Tier.SCORE, Tier.TAILOR)] == [LITE, FLASH, FLASH]
