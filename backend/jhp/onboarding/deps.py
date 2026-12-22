"""How routers and the worker handler obtain the WizardService.

jhp/wiring.py (WP11) calls `configure(factory)` with a function that builds the service from the real
engine, SettingsRepo, SecretStore and the other packages' ports. Until then the routes answer 503, which is
also what the API tests rely on (they override `get_service` with a fake-backed service).
"""
from __future__ import annotations

from collections.abc import Callable

from fastapi import HTTPException

from contracts.ports import LLMRouter

from jhp.onboarding.wizard import WizardService

_factory: Callable[[], WizardService] | None = None


def configure(factory: Callable[[], WizardService] | None) -> None:
    global _factory
    _factory = factory


def build_service() -> WizardService:
    """Used by the worker handler; raises RuntimeError when nothing has been wired."""
    if _factory is None:
        raise RuntimeError("onboarding service is not wired")
    return _factory()


def get_service() -> WizardService:
    """FastAPI dependency for the WP8 routers."""
    try:
        return build_service()
    except RuntimeError:
        raise HTTPException(status_code=503, detail="onboarding service is not configured") from None


_llm_factory: Callable[[], LLMRouter] | None = None


def configure_llm(factory: Callable[[], LLMRouter] | None) -> None:
    """WP11's wiring supplies the WP4 LLMRouter used by the propose_template handler."""
    global _llm_factory
    _llm_factory = factory


def build_llm() -> LLMRouter:
    if _llm_factory is None:
        raise RuntimeError("LLM router is not wired")
    return _llm_factory()
