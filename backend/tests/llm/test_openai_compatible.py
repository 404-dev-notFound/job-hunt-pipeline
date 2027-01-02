import asyncio
import json

import httpx
import pytest

from contracts.compatible import bind_api_key, normalize_api_base
from contracts.models import Tier
from jhp.llm.errors import ProviderError
from jhp.llm.providers.openai_compatible import OpenAiCompatibleProvider
from tests.llm.helpers import GOOD_TRIAGE, FakeSecrets, Recorder, make_request

BASE = "https://provider.example/api/v1"
KEY = "compatible-test-key"


def reply(text):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}, "finish_reason": "stop"}],
                                    "usage": {"prompt_tokens": 200, "completion_tokens": 40,
                                              "prompt_tokens_details": {"cached_tokens": 12}}})


def provider(recorder, base=BASE, secrets=None):
    return OpenAiCompatibleProvider(models=dict.fromkeys(Tier, "organization/new-model"), base_url=base,
                                    transport=recorder.transport, secrets=secrets or FakeSecrets({
                                        "ai:openai_compatible": bind_api_key(KEY, BASE),
                                    }))


@pytest.mark.parametrize("valid", [True, False])
def test_openrouter_counts_both_reported_costs_even_if_repair_fails(valid):
    from jhp.llm.catalog import OPENROUTER_BASE
    from jhp.pipeline.context import pricing_sources

    def answer(text, usd):
        data = reply(text).json()
        data["usage"]["cost"] = usd
        return httpx.Response(200, json=data)

    recorder = Recorder(answer("invalid", 0.01), answer(json.dumps(GOOD_TRIAGE) if valid else "invalid", 0.02), lib=httpx)
    secrets = FakeSecrets({"ai:openai_compatible": bind_api_key(KEY, OPENROUTER_BASE)})
    client = provider(recorder, OPENROUTER_BASE, secrets)
    token = pricing_sources.set(set())
    try:
        if valid:
            assert asyncio.run(client.complete(make_request())).est_cost_usd == pytest.approx(0.03)
        else:
            with pytest.raises(ProviderError) as err:
                asyncio.run(client.complete(make_request()))
            assert err.value.spent_usd == pytest.approx(0.03)
        assert pricing_sources.get() == {"OpenRouter reported cost"}
    finally:
        pricing_sources.reset(token)


def test_schema_fallback_validates_repairs_and_accounts_for_both_calls():
    recorder = Recorder(httpx.Response(400), reply("invalid response with private data"),
                        reply(json.dumps(GOOD_TRIAGE)), lib=httpx)
    result = asyncio.run(provider(recorder).complete(make_request()))
    first, second, third = recorder.bodies()
    assert first["response_format"]["type"] == "json_schema"
    assert second["response_format"]["type"] == third["response_format"]["type"] == "json_object"
    assert "previous reply" in third["messages"][-1]["content"]
    assert "private data" not in third["messages"][-1]["content"]
    assert result.parsed == GOOD_TRIAGE
    assert (result.model, result.tokens_in, result.tokens_out, result.tokens_cached) == (
        "organization/new-model", 400, 80, 24)
    assert result.est_cost_usd > 0
    assert all(str(req.url) == f"{BASE}/chat/completions" for req in recorder.requests)


def test_key_is_sent_only_to_bound_origin_and_redirect_is_never_followed(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://other.example/v1")
    monkeypatch.setenv("HTTPS_PROXY", "https://proxy.example")
    recorder = Recorder(httpx.Response(307, headers={"Location": "https://redirect.example/chat/completions"}), lib=httpx)
    assert not asyncio.run(provider(recorder).test_connection()).ok
    assert len(recorder.requests) == 1 and recorder.requests[0].headers["Authorization"] == f"Bearer {KEY}"
    moved = provider(recorder, "https://other.example/v1")
    with pytest.raises(ProviderError, match="save a key"):
        asyncio.run(moved.complete(make_request()))
    assert len(recorder.requests) == 1


def test_local_endpoint_can_work_without_a_key():
    recorder = Recorder(reply(json.dumps(GOOD_TRIAGE)), lib=httpx)
    result = asyncio.run(provider(recorder, "http://host.docker.internal:1234/v1", FakeSecrets()).complete(make_request()))
    assert result.parsed == GOOD_TRIAGE
    assert "Authorization" not in recorder.requests[0].headers


@pytest.mark.parametrize("url", ["http://provider.example/v1", "https://secret@host.example/v1",
                                 "https://host.example/v1?key=password", "https://host.example/v1#local",
                                 "http://169.254.169.254/v1", "https://host.example/v1/chat/completions"])
def test_invalid_base_urls_are_rejected(url):
    with pytest.raises(ValueError):
        normalize_api_base(url)
