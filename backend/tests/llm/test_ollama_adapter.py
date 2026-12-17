import asyncio
import json

import httpx
import pytest
from contracts.models import Tier
from contracts.ports import LLMError

from jhp.llm.providers.ollama import OllamaProvider, ollama_url_from_env
from tests.llm.helpers import GOOD_TRIAGE, Recorder, json_response, make_request, no_sleep

MODELS = {Tier.TRIAGE: "llama3.1:8b", Tier.SCORE: "llama3.1:8b", Tier.TAILOR: "llama3.1:8b"}
CHAT_OK = {"model": "llama3.1:8b", "message": {"role": "assistant", "content": json.dumps(GOOD_TRIAGE)},
           "done": True, "done_reason": "stop", "prompt_eval_count": 900, "eval_count": 70}


def make(rec, **kw):
    return OllamaProvider(models=MODELS, base_url="http://ollama.test:11434", transport=rec.transport,
                          sleep=no_sleep, **kw)


def run(coro):
    return asyncio.run(coro)


def rec_of(*responses):
    return Recorder(*responses, lib=httpx)


def ok(body=CHAT_OK, status=200):
    return json_response(body, status, lib=httpx)


def test_sends_schema_format_no_tools_and_zero_cost():
    rec = rec_of(ok())
    result = run(make(rec).complete(make_request()))
    body = rec.bodies()[0]
    assert body["format"]["type"] == "object" and "tools" not in body and body["stream"] is False
    assert body["options"]["num_predict"] == 600
    assert result.est_cost_usd == 0.0 and (result.tokens_in, result.tokens_out) == (900, 70)
    assert str(rec.requests[0].url) == "http://ollama.test:11434/api/chat"


def test_untrusted_text_is_only_in_the_user_message():
    rec = rec_of(ok())
    run(make(rec).complete(make_request()))
    system, user = rec.bodies()[0]["messages"]
    assert "Senior ML engineer" not in system["content"] and "Senior ML engineer" in user["content"]


@pytest.mark.parametrize("tier", [Tier.SCORE, Tier.TAILOR])
def test_refuses_tiers_other_than_triage_without_a_network_call(tier):
    rec = rec_of(ok())
    with pytest.raises(LLMError) as err:
        run(make(rec).complete(make_request(tier=tier, prompt_name="triage")))
    assert err.value.code == "bad_output" and rec.requests == []


def test_length_stop_fails_closed():
    rec = rec_of(ok(dict(CHAT_OK, done_reason="length")))
    with pytest.raises(LLMError) as err:
        run(make(rec).complete(make_request()))
    assert err.value.code == "bad_output"


def test_connect_error_is_network_and_retried_twice():
    rec = rec_of(httpx.ConnectError("refused"))
    with pytest.raises(LLMError) as err:
        run(make(rec).complete(make_request()))
    assert err.value.code == "network" and len(rec.requests) == 3


def test_missing_model_is_not_retried():
    rec = rec_of(ok({"error": "model not found"}, 404))
    with pytest.raises(LLMError) as err:
        run(make(rec).complete(make_request()))
    assert err.value.code == "bad_output" and len(rec.requests) == 1


def test_repair_once_on_invalid_json():
    rec = rec_of(ok(dict(CHAT_OK, message={"role": "assistant", "content": "nope"})), ok())
    assert run(make(rec).complete(make_request())).parsed["cv_match"] == 5 and len(rec.requests) == 2


def test_test_connection_lists_models():
    rec = rec_of(ok(), ok({"models": [{"name": "llama3.1:8b"}, {"name": "qwen3:8b"}]}))
    result = run(make(rec).test_connection())
    assert result.ok and result.models == ["llama3.1:8b", "qwen3:8b"]


def test_url_comes_from_the_environment_and_is_validated():
    assert ollama_url_from_env({}) == "http://host.docker.internal:11434"
    assert ollama_url_from_env({"JHP_OLLAMA_URL": "http://192.168.1.5:11434/"}) == "http://192.168.1.5:11434"
    for bad in ("ftp://x", "http://user:pw@host", "http://host/api", "http://host?x=1", "not a url"):
        with pytest.raises(ValueError):
            ollama_url_from_env({"JHP_OLLAMA_URL": bad})
