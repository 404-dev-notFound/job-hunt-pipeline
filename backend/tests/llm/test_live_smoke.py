"""Optional live smoke test: skipped unless JHP_LLM_LIVE=1 and JHP_LIVE_TEST_ANTHROPIC_KEY is set in the shell.

The key is read from the environment only here, in test code, and handed to the provider through a fake
SecretStore like any other key. It is never printed. Costs a few tenths of a cent.
"""
import asyncio
import os

import pytest
from contracts.models import DEFAULT_MODELS

from jhp.llm.prompts import PromptLibrary
from jhp.llm.providers.anthropic import AnthropicProvider
from tests.llm.helpers import FakeSecrets

KEY = os.environ.get("JHP_LIVE_TEST_ANTHROPIC_KEY", "")
pytestmark = pytest.mark.skipif(os.environ.get("JHP_LLM_LIVE") != "1" or not KEY, reason="live LLM smoke test is opt-in")


def test_live_triage_returns_schema_valid_output():
    provider = AnthropicProvider(models=dict(DEFAULT_MODELS), secrets=FakeSecrets({"ai:anthropic": KEY}))
    request = PromptLibrary().build_request(
        "triage", untrusted_text="Machine Learning Engineer at Example Analytics, Dubai. Python and model serving.",
        context={"profile_summary": "Target roles: machine learning engineer. Locations: UAE."})
    result = asyncio.run(provider.complete(request))
    assert result.parsed["reason"] and KEY not in str(result.parsed)
