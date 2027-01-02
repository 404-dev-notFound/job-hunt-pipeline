"""Model catalog and price table, kept as data (catalog.json) with a version and an 'estimate' label.

Prices are estimates for the visible spend chip and the caps; the provider console is the source of
truth. Unknown model ids are priced at the provider's most expensive row so caps never under-count.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from contracts.models import DEFAULT_MODELS, QUALITY_MODEL, Tier

CATALOG_PATH = Path(__file__).with_name("catalog.json")
OPENROUTER_BASE = "https://openrouter.ai/api/v1"
PRICE_UNIT = 1_000_000


@dataclass(frozen=True)
class Usage:
    """Token counts of one call. input_tokens excludes cache reads and writes (Anthropic convention)."""

    input_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0

    @property
    def total_in(self) -> int:
        return self.input_tokens + self.cache_write_tokens + self.cache_read_tokens

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input_tokens + other.input_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.output_tokens + other.output_tokens,
        )


class Catalog:
    def __init__(self, data: dict[str, Any]) -> None:
        self._data = data

    @property
    def version(self) -> str:
        return str(self._data["catalog_version"])

    @property
    def label(self) -> str:
        return str(self._data["label"])

    def known(self, model: str) -> bool:
        return model in self._data["models"]

    def provider_of(self, model: str) -> str | None:
        row = self._data["models"].get(model)
        return None if row is None else str(row["provider"])

    def supports_effort(self, model: str) -> bool:
        return bool(self._data["models"].get(model, {}).get("effort", False))

    def default_effort(self, tier: Tier) -> str:
        return str(self._data["default_effort"][tier.value])

    def thinking_headroom(self, model: str, tier: Tier) -> int:
        """Extra output tokens reserved for thinking on models that think by default."""
        if not (self.supports_effort(model) or self._data["models"].get(model, {}).get("thinks", False)):
            return 0
        return int(self._data["thinking_headroom_tokens"][self.default_effort(tier)])

    def default_models(self, provider: str) -> dict[Tier, str]:
        row = self._data["provider_defaults"][provider]
        return {Tier(tier): model for tier, model in row.items()}

    @property
    def gemini_limits(self) -> dict[str, dict[str, int]]:
        return {model: dict(row) for model, row in self._data["gemini_limits"].items()}

    def thinking_levels(self, model: str) -> tuple[str, ...]:
        """What the model accepts, lowest first; an unknown model gets the two every Gemini 3 model takes."""
        return tuple(self._data["models"].get(model, {}).get("thinking_levels", ("LOW", "MEDIUM")))

    def better_model(self, provider: str, prompt_name: str, tier: Tier, tier_model: str) -> tuple[str, int] | None:
        """(model, requests to keep free) of the scarce model preferred for this prompt; None when the user chose the tier's."""
        row = self._data["better_models"].get(provider, {}).get(prompt_name)
        if row is None or tier_model != self.default_models(provider)[tier]:
            return None
        return str(row["model"]), int(row["keep_free"])

    def fallback_models(self, provider: str) -> tuple[str, ...]:
        """The provider's own models that take over, in order."""
        return tuple(self._data["fallback_models"].get(provider, ()))

    def pricing_label(self, model: str, base_url: str | None) -> str:
        if base_url == OPENROUTER_BASE and model in self._data.get("openrouter_prices", {}):
            return "OpenRouter catalog estimate"
        return "fallback estimate"

    def _prices(self, model: str, provider: str, prompt_tokens: int, base_url: str | None = None) -> tuple[float, float, float]:
        row = self._data["models"].get(model)
        if row is None or (provider == "openai_compatible" and row.get("provider") != provider):
            row = self._data["unknown_model_price"].get(provider) or self._data["unknown_model_price"]["anthropic"]
        if provider == "openai_compatible" and base_url == OPENROUTER_BASE:
            row = self._data.get("openrouter_prices", {}).get(model, row)
        long_context = prompt_tokens > row.get("long_threshold", 1 << 60)
        price_in = row["in_long"] if long_context else row["in"]
        price_out = row["out_long"] if long_context else row["out"]
        return float(price_in), float(price_out), float(row["cache_read"])

    def estimate_cost(self, model: str, provider: str, usage: Usage, base_url: str | None = None) -> float:
        price_in, price_out, price_cache = self._prices(model, provider, usage.total_in, base_url)
        multiplier = float(self._data["cache_write_multiplier"])
        total = (
            usage.input_tokens * price_in
            + usage.cache_write_tokens * price_in * multiplier
            + usage.cache_read_tokens * price_cache
            + usage.output_tokens * price_out
        )
        return total / PRICE_UNIT


@lru_cache(maxsize=1)
def load_catalog() -> Catalog:
    return Catalog(json.loads(CATALOG_PATH.read_text(encoding="utf-8")))


def model_for_tier(tier: Tier, models: dict[Tier, str], quality_opus: bool, provider: str) -> str:
    """tier -> model id. quality_opus swaps TAILOR to Opus on Anthropic only when the user left the default."""
    catalog = load_catalog()
    chosen = models.get(tier)
    if not chosen or catalog.provider_of(chosen) not in (None, provider):
        chosen = catalog.default_models(provider)[tier]
    if provider == "anthropic" and quality_opus and tier is Tier.TAILOR and chosen == DEFAULT_MODELS[Tier.TAILOR]:
        return QUALITY_MODEL
    return chosen
