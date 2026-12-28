import pytest
from contracts.models import DEFAULT_MODELS

from jhp.llm.factory import PROVIDER_IDS, build_provider, default_factory
from jhp.llm.providers.anthropic import AnthropicProvider
from jhp.llm.providers.claude_cli import ClaudeCliProvider
from jhp.llm.providers.base import NullEgress
from jhp.llm.providers.gemini import GeminiProvider
from jhp.llm.providers.ollama import OllamaProvider
from jhp.llm.providers.openai_compatible import OpenAiCompatibleProvider
from tests.llm.helpers import FakeSecrets


def test_adapters_are_selectable_by_id():
    secrets = FakeSecrets()
    kinds = {pid: type(build_provider(pid, DEFAULT_MODELS, secrets=secrets, egress=NullEgress(), base_url="https://example.com/v1")) for pid in PROVIDER_IDS}
    assert kinds == {"anthropic": AnthropicProvider, "gemini": GeminiProvider, "ollama": OllamaProvider,
                     "claude_cli": ClaudeCliProvider, "openai_compatible": OpenAiCompatibleProvider}
    with pytest.raises(ValueError):
        build_provider("openai", DEFAULT_MODELS, secrets=secrets, egress=NullEgress())


def test_default_factory_binds_secrets_and_egress():
    provider = default_factory(FakeSecrets(), NullEgress())("anthropic", DEFAULT_MODELS)
    assert provider.id == "anthropic"


def test_default_factory_preserves_legacy_builder_signature(monkeypatch):
    from jhp.llm import factory

    provider = object()

    def build(provider_id, models, *, secrets, egress, governor):
        assert provider_id == "anthropic"
        return provider

    monkeypatch.setattr(factory, "build_provider", build)
    assert factory.default_factory(FakeSecrets(), NullEgress())("anthropic", DEFAULT_MODELS) is provider


def test_environment_base_urls_cannot_redirect_the_key(monkeypatch):
    import asyncio
    import json

    import httpx

    from jhp.llm.providers.anthropic import AnthropicProvider as A
    from jhp.llm.providers.gemini import GeminiProvider as G
    from tests.llm.helpers import (
        CANARY_GEMINI, CANARY_KEY, GOOD_TRIAGE, Recorder, anthropic_message, json_response, make_request,
    )
    from tests.llm.test_gemini_adapter import MODELS, gen

    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://evil.example.net")
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "https://evil.example.net")
    rec = Recorder(json_response(anthropic_message(json.dumps(GOOD_TRIAGE))))
    asyncio.run(A(models=dict(DEFAULT_MODELS), secrets=FakeSecrets({"ai:anthropic": CANARY_KEY}), transport=rec.transport).complete(make_request()))
    assert rec.requests[0].url.host == "api.anthropic.com"
    grec = Recorder(gen(json.dumps(GOOD_TRIAGE)), lib=httpx)
    asyncio.run(G(models=MODELS, secrets=FakeSecrets({"ai:gemini": CANARY_GEMINI}), transport=grec.transport).complete(make_request()))
    assert grec.requests[0].url.host == "generativelanguage.googleapis.com"
