"""Loaded automatically by Python when this directory is on PYTHONPATH (only tests/e2e/compose.e2e.yaml does that,
and only for the worker). With JHP_E2E_FAKES=1 the AI provider factory returns the scripted fake instead of the
real adapters; without the variable this file does nothing. The shipped images neither contain nor reference it."""
import os

if os.environ.get("JHP_E2E_FAKES") == "1":
    import jhp.llm.factory as factory
    from fake_llm import ScriptedProvider

    def build_provider(provider_id, models, *, secrets, egress, governor=None):
        return ScriptedProvider(models=models, secrets=secrets, egress=egress)

    factory.build_provider = build_provider
