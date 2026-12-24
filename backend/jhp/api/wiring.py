"""Bind the api's late-bound dependencies to the services the lifespan opened (WP11).

Routers that cannot receive their service by plain FastAPI dependency (the wizard service is built per call by
`jhp.onboarding.deps`, the usage service is an override point) are connected here, once per app start, and
disconnected on shutdown. Import-pure: nothing here reaches the network (scripts/check_egress.py).
"""
from __future__ import annotations

from fastapi import FastAPI

from jhp.api.routers.usage import get_usage_service
from jhp.composition import build_cv_api_services, build_wizard_service
from jhp.cv import deps as cv_deps
from jhp.db.bootstrap import Services
from jhp.integrations.wiring import IntegrationServices
from jhp.llm.ledger import UsageLedger
from jhp.llm.usage import UsageService
from jhp.onboarding import deps as onboarding_deps
from jhp.pipeline.clock import SystemClock
from jhp.sources.seeds import import_default_seed


def wire_api(app: FastAPI, services: Services) -> None:
    clock = SystemClock()
    import_default_seed(services.engine)  # first run: the shipped sources; later runs: nothing changes
    app.state.engine = services.engine
    onboarding_deps.configure(lambda: build_wizard_service(services.engine, services.settings, services.secrets, clock))
    app.state.integration_services = IntegrationServices.create(
        services.engine, services.secrets, services.settings, clock=clock, extension_id=services.config.extension_id,
        public_origin=services.config.public_origin, contacts=services.contacts)
    cv_deps.configure(build_cv_api_services(services.engine, services.config, clock))
    usage = UsageService(UsageLedger(services.engine, clock), services.settings)
    app.dependency_overrides[get_usage_service] = lambda: usage


def unwire_api(app: FastAPI) -> None:
    onboarding_deps.configure(None)
    cv_deps.configure(None)
    app.state.integration_services = None
    app.dependency_overrides.pop(get_usage_service, None)
    app.state.engine = None
