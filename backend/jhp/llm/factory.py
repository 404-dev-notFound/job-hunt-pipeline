"""Builds provider adapters. Keys are read by the adapters through the SecretStore, never passed in here."""
from __future__ import annotations

from collections.abc import Mapping

from contracts.models import Tier
from contracts.ports import LLMProvider, SecretStore

from jhp.llm.governor import Governor
from jhp.llm.pacing import shared_pacer
from jhp.llm.providers.anthropic import AnthropicProvider
from jhp.llm.providers.base import EgressPort
from jhp.llm.providers.claude_cli import ClaudeCliProvider
from jhp.llm.providers.gemini import GeminiProvider
from jhp.llm.providers.ollama import OllamaProvider

PROVIDER_IDS = ("anthropic", "gemini", "ollama", "claude_cli")


def build_provider(provider_id: str, models: Mapping[Tier, str], *, secrets: SecretStore, egress: EgressPort,
                   governor: Governor | None = None) -> LLMProvider:
    if provider_id == "anthropic":
        return AnthropicProvider(models=models, secrets=secrets, egress=egress)
    if provider_id == "gemini":
        return GeminiProvider(models=models, secrets=secrets, egress=egress, pacer=shared_pacer("gemini"), governor=governor)
    if provider_id == "ollama":
        return OllamaProvider(models=models, egress=egress)
    if provider_id == "claude_cli":
        return ClaudeCliProvider(models=models, secrets=secrets, egress=egress)
    raise ValueError(f"unknown AI provider {provider_id!r}")


def default_factory(secrets: SecretStore, egress: EgressPort, governor: Governor | None = None):
    """A ProviderFactory for Router: (provider_id, tier->model) -> provider."""

    def factory(provider_id: str, models: Mapping[Tier, str]) -> LLMProvider:
        return build_provider(provider_id, models, secrets=secrets, egress=egress, governor=governor)

    return factory
