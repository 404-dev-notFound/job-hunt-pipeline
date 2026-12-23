"""How the WP9 routers and worker handlers get their collaborators.

WP11's `jhp/wiring.py` builds one `IntegrationServices` and stores it on `app.state.integration_services` (API)
and passes it to the handlers (worker). Until then the routers answer 503, and tests inject fakes.
"""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException, Request
from sqlalchemy import Engine

from contracts.ports import Clock, ContactsRepo, SecretStore, SettingsRepo
from jhp.integrations.store import SystemClock


@dataclass
class IntegrationServices:
    engine: Engine
    secrets: SecretStore
    settings: SettingsRepo
    clock: Clock
    extension_id: str = ""              # JHP_EXTENSION_ID: empty means "no extension tokens are usable"
    public_origin: str = "http://127.0.0.1:8765"  # JHP_PUBLIC_ORIGIN
    contacts: ContactsRepo | None = None

    @classmethod
    def create(cls, engine: Engine, secrets: SecretStore, settings: SettingsRepo, **kwargs) -> IntegrationServices:
        return cls(engine=engine, secrets=secrets, settings=settings, clock=kwargs.pop("clock", None) or SystemClock(), **kwargs)


def get_services(request: Request) -> IntegrationServices:
    services = getattr(request.app.state, "integration_services", None)
    if services is None:
        raise HTTPException(status_code=503, detail="integrations are not available yet")
    return services
