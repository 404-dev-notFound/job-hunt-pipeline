import pytest
from contracts.models import DEFAULT_MODELS, QUALITY_MODEL, Tier

from jhp.llm.catalog import Usage, load_catalog, model_for_tier


def test_catalog_is_versioned_and_labelled_estimate():
    catalog = load_catalog()
    assert catalog.version and catalog.label == "estimate"


def test_prices_match_the_plan_table():
    catalog = load_catalog()
    one_m = Usage(input_tokens=1_000_000, output_tokens=1_000_000)
    short = Usage(input_tokens=50_000, output_tokens=50_000)
    assert catalog.estimate_cost("claude-haiku-5-5", "anthropic", short) == pytest.approx(0.03)
    assert catalog.estimate_cost("claude-haiku-5-5", "anthropic", one_m) == pytest.approx(3.0)  # long-prompt price
    assert catalog.estimate_cost("claude-sonnet-5-5", "anthropic", one_m) == pytest.approx(12.0)
    assert catalog.estimate_cost("claude-opus-5-5", "anthropic", one_m) == pytest.approx(24.0)


def test_cache_read_and_write_pricing():
    catalog = load_catalog()
    usage = Usage(cache_write_tokens=1_000_000, cache_read_tokens=1_000_000)
    assert catalog.estimate_cost("claude-sonnet-5-5", "anthropic", usage) == pytest.approx(2.5 + 0.10)


def test_haiku_long_prompt_tier():
    cost = load_catalog().estimate_cost("claude-haiku-5-5", "anthropic", Usage(input_tokens=200_000))
    assert cost == pytest.approx(0.10)  # 200k tokens at the $0.50/MTok long-prompt price


def test_unknown_model_is_priced_conservatively_and_ollama_is_free():
    catalog = load_catalog()
    usage = Usage(input_tokens=1_000_000)
    assert catalog.estimate_cost("claude-unknown-9", "anthropic", usage) >= 4.0
    assert catalog.estimate_cost("llama3.1:8b", "ollama", usage) == 0.0


def test_tier_to_model_defaults_and_opus_toggle():
    assert model_for_tier(Tier.TRIAGE, dict(DEFAULT_MODELS), False, "anthropic") == "claude-haiku-5-5"
    assert model_for_tier(Tier.SCORE, dict(DEFAULT_MODELS), True, "anthropic") == "claude-sonnet-5-5"
    assert model_for_tier(Tier.TAILOR, dict(DEFAULT_MODELS), True, "anthropic") == QUALITY_MODEL


def test_foreign_provider_models_fall_back_to_the_provider_defaults():
    assert model_for_tier(Tier.TRIAGE, dict(DEFAULT_MODELS), False, "gemini") == "gemini-3.1-flash-lite"
    assert model_for_tier(Tier.TRIAGE, {Tier.TRIAGE: "llama3.2:3b"}, False, "ollama") == "llama3.2:3b"
