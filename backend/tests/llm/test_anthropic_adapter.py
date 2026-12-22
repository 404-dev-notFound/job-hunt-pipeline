import asyncio
import json

import httpx2
import pytest
from contracts.models import DEFAULT_MODELS, Tier
from contracts.ports import LLMError

from jhp.llm.providers.anthropic import AnthropicProvider
from tests.llm.helpers import (
    CANARY_KEY, GOOD_TRIAGE, Recorder, anthropic_message, fixture, json_response, make_request, no_sleep,
)

OK = json_response(anthropic_message(json.dumps(GOOD_TRIAGE)))


def provider(recorder, secrets, egress=None, **kw):
    return AnthropicProvider(models=dict(DEFAULT_MODELS), secrets=secrets, transport=recorder.transport,
                             egress=egress, sleep=no_sleep, rng=lambda: 0.5, **kw)


def run(coro):
    return asyncio.run(coro)


def test_uses_output_config_format_and_effort(secrets):
    rec = Recorder(OK)
    result = run(provider(rec, secrets).complete(make_request()))
    body = rec.bodies()[0]
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert body["output_config"]["format"]["schema"]["type"] == "object"
    assert body["output_config"]["effort"] == "low"
    assert body["model"] == "claude-haiku-5-5"
    assert result.parsed["archetype_fit"] == 4 and result.model == "claude-haiku-5-5"


def test_no_tools_no_tool_choice_no_thinking_no_prefill(secrets):
    rec = Recorder(OK)
    run(provider(rec, secrets).complete(make_request()))
    body = rec.bodies()[0]
    for forbidden in ("tools", "tool_choice", "thinking", "stop_sequences"):
        assert forbidden not in body
    assert body["messages"][-1]["role"] == "user"


def test_cache_control_on_last_prefix_block_and_untrusted_only_in_user_turn(secrets):
    rec = Recorder(OK)
    run(provider(rec, secrets).complete(make_request(prefix_blocks=["Rubric.", "Profile."])))
    body = rec.bodies()[0]
    assert [b.get("cache_control") for b in body["system"]] == [None, None, {"type": "ephemeral"}]
    system_text = json.dumps(body["system"])
    assert "Senior ML engineer" not in system_text and "untrusted_posting" not in system_text
    user_text = body["messages"][0]["content"][0]["text"]
    assert user_text.startswith("<untrusted_posting id=") and "Senior ML engineer" in user_text


def test_max_tokens_is_the_request_cap_plus_thinking_headroom(secrets):
    rec = Recorder(OK)
    run(provider(rec, secrets).complete(make_request(max_output_tokens=600)))
    assert rec.bodies()[0]["max_tokens"] == 600 + 1024


def test_key_only_in_the_header_never_in_the_body(secrets):
    rec = Recorder(OK)
    run(provider(rec, secrets).complete(make_request()))
    assert rec.requests[0].headers["authorization"] == f"Bearer {CANARY_KEY}"
    assert CANARY_KEY not in rec.requests[0].content.decode()


def test_usage_cache_and_cost(secrets):
    usage = {"input_tokens": 200, "output_tokens": 100, "cache_creation_input_tokens": 1000, "cache_read_input_tokens": 3000}
    rec = Recorder(json_response(anthropic_message(json.dumps(GOOD_TRIAGE), usage=usage)))
    result = run(provider(rec, secrets).complete(make_request()))
    assert (result.tokens_in, result.tokens_out, result.tokens_cached) == (4200, 100, 3000)
    expected = (200 * 0.10 + 1000 * 0.10 * 1.25 + 3000 * 0.01 + 100 * 0.50) / 1_000_000
    assert result.est_cost_usd == pytest.approx(expected)


def test_refusal_maps_to_bad_output(secrets):
    rec = Recorder(json_response(anthropic_message("", stop="refusal")))
    with pytest.raises(LLMError) as err:
        run(provider(rec, secrets).complete(make_request()))
    assert err.value.code == "bad_output" and len(rec.requests) == 1


def test_truncated_output_fails_closed_without_repair(secrets):
    rec = Recorder(json_response(anthropic_message('{"archetype_fit": 4', stop="max_tokens")))
    with pytest.raises(LLMError) as err:
        run(provider(rec, secrets).complete(make_request()))
    assert err.value.code == "bad_output" and len(rec.requests) == 1


@pytest.mark.parametrize(("name", "status", "code"), [
    ("anthropic_401.json", 401, "invalid_key"), ("anthropic_403.json", 403, "invalid_key"),
    ("anthropic_credit_400.json", 400, "no_credit"), ("anthropic_schema_400.json", 400, "bad_output"),
])
def test_no_retry_on_auth_credit_and_invalid_requests(secrets, name, status, code):
    rec = Recorder(json_response(fixture(name), status))
    with pytest.raises(LLMError) as err:
        run(provider(rec, secrets).complete(make_request()))
    assert err.value.code == code and len(rec.requests) == 1


def test_no_retry_on_401_message_has_no_provider_text(secrets):
    rec = Recorder(json_response(fixture("anthropic_401.json"), 401))
    with pytest.raises(LLMError) as err:
        run(provider(rec, secrets).complete(make_request()))
    assert "x-api-key" not in str(err.value) and CANARY_KEY not in str(err.value)


def test_retries_429_then_succeeds_with_jittered_backoff(secrets):
    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)

    rec = Recorder(json_response(fixture("anthropic_429.json"), 429, {"retry-after": "3"}),
                   json_response(fixture("anthropic_529.json"), 529), OK)
    prov = AnthropicProvider(models=dict(DEFAULT_MODELS), secrets=secrets, transport=rec.transport,
                             sleep=sleep, rng=lambda: 0.5)
    assert run(prov.complete(make_request())).parsed["archetype_fit"] == 4
    assert len(rec.requests) == 3 and sleeps[0] >= 3 and sleeps[1] > 0


def test_gives_up_after_two_retries(secrets):
    rec = Recorder(json_response(fixture("anthropic_529.json"), 529))
    with pytest.raises(LLMError) as err:
        run(provider(rec, secrets).complete(make_request()))
    assert err.value.code == "overloaded" and len(rec.requests) == 3


def test_connection_error_is_network_after_retries(secrets):
    rec = Recorder(httpx2.ConnectError("boom"))
    with pytest.raises(LLMError) as err:
        run(provider(rec, secrets).complete(make_request()))
    assert err.value.code == "network" and len(rec.requests) == 3


def test_invalid_output_is_repaired_once(secrets):
    bad = json_response(anthropic_message('{"archetype_fit": 9, "reason": "x"}'))
    rec = Recorder(bad, OK)
    result = run(provider(rec, secrets).complete(make_request()))
    assert result.parsed["archetype_fit"] == 4 and len(rec.requests) == 2
    repair_turns = rec.bodies()[1]["messages"]
    assert [m["role"] for m in repair_turns] == ["user"]  # the rejected output is never echoed back
    assert "archetype_fit" in repair_turns[0]["content"][-1]["text"]


def test_second_invalid_output_fails_closed_and_reports_spend(secrets):
    rec = Recorder(json_response(anthropic_message("not json at all")))
    with pytest.raises(LLMError) as err:
        run(provider(rec, secrets).complete(make_request()))
    assert err.value.code == "bad_output" and len(rec.requests) == 2
    assert err.value.spent.output_tokens == 160


def test_missing_key_never_calls_the_network(secrets):
    secrets.values.clear()
    rec = Recorder(OK)
    with pytest.raises(LLMError) as err:
        run(provider(rec, secrets).complete(make_request()))
    assert err.value.code == "invalid_key" and rec.requests == []


def test_key_echoed_by_the_model_is_discarded(secrets):
    leaky = dict(GOOD_TRIAGE, reason=f"the key is {CANARY_KEY}")
    rec = Recorder(json_response(anthropic_message(json.dumps(leaky))))
    with pytest.raises(LLMError) as err:
        run(provider(rec, secrets).complete(make_request()))
    assert err.value.code == "bad_output" and CANARY_KEY not in str(err.value)


def test_egress_rows_record_host_only(secrets, egress):
    rec = Recorder(json_response(fixture("anthropic_429.json"), 429), OK)
    run(provider(rec, secrets, egress).complete(make_request()))
    assert [(h, p, s) for h, p, s, _ in egress.rows] == [
        ("api.anthropic.com", "ai", "rate_limited"), ("api.anthropic.com", "ai", "ok")]


def test_test_connection_ok_lists_models_and_never_echoes_the_key(secrets):
    rec = Recorder(OK, json_response(fixture("anthropic_models.json")))
    result = run(provider(rec, secrets).test_connection())
    assert result.ok and result.status == "ok" and "claude-sonnet-5-5" in result.models
    assert CANARY_KEY not in result.model_dump_json()
    assert rec.bodies()[0]["max_tokens"] == 16


@pytest.mark.parametrize(("name", "status", "expected"), [
    ("anthropic_401.json", 401, "invalid_key"), ("anthropic_credit_400.json", 400, "no_credit"),
    ("anthropic_403.json", 403, "org_not_allowed"), ("anthropic_429.json", 429, "rate_limited"),
])
def test_test_connection_reports_exact_categories(secrets, name, status, expected):
    rec = Recorder(json_response(fixture(name), status))
    result = run(provider(rec, secrets).test_connection())
    assert not result.ok and result.status == expected
    assert CANARY_KEY not in result.model_dump_json()
    assert len(rec.requests) == 1


def test_opus_tailor_toggle_model_is_sent(secrets):
    models = dict(DEFAULT_MODELS) | {Tier.TAILOR: "claude-opus-5-5"}
    rec = Recorder(json_response(anthropic_message(json.dumps(GOOD_TRIAGE), model="claude-opus-5-5")))
    prov = AnthropicProvider(models=models, secrets=secrets, transport=rec.transport, sleep=no_sleep)
    req = make_request(tier=Tier.TAILOR, prompt_name="triage")
    run(prov.complete(req))
    assert rec.bodies()[0]["model"] == "claude-opus-5-5" and rec.bodies()[0]["output_config"]["effort"] == "medium"
