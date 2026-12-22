"""GET/PUT /api/settings. PUT replaces the user-owned fields only; wizard, ack time and key status are server-owned."""
from __future__ import annotations

from fastapi import APIRouter

from contracts.models import Settings, SettingsUpdate
from jhp.api.deps import ServicesDep

router = APIRouter()


@router.get("/api/settings", response_model=Settings)
def read_settings(services: ServicesDep) -> Settings:
    return services.settings.get()


@router.put("/api/settings", response_model=Settings)
def replace_settings(body: SettingsUpdate, services: ServicesDep) -> Settings:
    updated = services.settings.replace_from_user(body)
    services.events.append("settings.update", "settings", "1")
    return updated
