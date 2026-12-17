import pytest
from contracts.models import DEFAULT_MODELS

from jhp.llm.factory import PROVIDER_IDS, build_provider, default_factory
from jhp.llm.providers.anthropic import AnthropicProvider
from jhp.llm.providers.base import NullEgress
from jhp.llm.providers.gemini import GeminiProvider
from jhp.llm.providers.ollama import OllamaProvider
from tests.llm.helpers import FakeSecrets


def test_adapters_are_selectable_by_id_and_openai_is_not_offered():
    secrets = FakeSecrets()
    kinds = {pid: type(build_provider(pid, DEFAULT_MODELS, secrets=secrets, egress=NullEgress())) for pid in PROVIDER_IDS}
    assert kinds == {"anthropic": AnthropicProvider, "gemini": GeminiProvider, "ollama": OllamaProvider}
    with pytest.raises(ValueError):
        build_provider("openai", DEFAULT_MODELS, secrets=secrets, egress=NullEgress())


def test_default_factory_binds_secrets_and_egress():
    provider = default_factory(FakeSecrets(), NullEgress())("anthropic", DEFAULT_MODELS)
    assert provider.id == "anthropic"


def test_no_user_supplied_base_url_anywhere():
    import inspect

    from jhp.llm.providers import anthropic, gemini

    for module in (anthropic, gemini):
        assert "base_url=" not in inspect.getsource(module)
