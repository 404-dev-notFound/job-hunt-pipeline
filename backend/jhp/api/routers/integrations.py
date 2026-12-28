"""GET/PUT /api/integrations/{alerts|gmail|apollo|tiers} (WP9).

alerts and gmail live in the `integrations` table (WP9 owns it); apollo and tiers are settings sections written
through SettingsRepo. Turning a risky tier (T2-T4) on re-enables sources paused by the wall circuit breaker;
turning Gmail off queues a revoke at Google. Secrets are never part of these bodies (PUT /api/secrets/{name}).
"""
from __future__ import annotations

from typing import Annotated, get_args

from fastapi import APIRouter, Body, Depends, HTTPException

from contracts.api_models import AlertsConfig, ApolloConfig, GmailConfig, IntegrationConfig, IntegrationInfo, TiersConfig
from contracts.models import IntegrationName, TaskKind
from jhp.integrations.store import EventLog, IntegrationsStore, TaskQueue
from jhp.integrations.urls import clean_https_url
from jhp.integrations.walls import SOURCES, WallLog
from jhp.integrations.wiring import IntegrationServices, get_services

router = APIRouter(tags=["integrations"])
_RISKY_TIERS = ("t2", "t3", "t4")
_STATUSES = {"off", "ok", "error", "needs_reconnect"}


def _stored(services: IntegrationServices, name: str, default: dict) -> tuple[dict, str, object]:
    row = IntegrationsStore(services.engine, services.clock).get(name)
    if row is None:
        return default, "off", None
    return row.config, row.status if row.status in _STATUSES else "off", row


def _info(services: IntegrationServices, name: str) -> IntegrationInfo:
    row = None
    if name == "alerts":
        config, status, row = _stored(services, name, {"name": "alerts", "enabled": False, "feeds": []})
        config = AlertsConfig.model_validate(config)
    elif name == "gmail":
        config, status, row = _stored(services, name, {"name": "gmail", "enabled": False, "sender_allowlist": []})
        config = GmailConfig.model_validate(config)
    elif name == "apollo":
        apollo = services.settings.get().apollo
        config = ApolloConfig(name="apollo", **apollo.model_dump())
        status = "ok" if apollo.enabled else "off"
    else:
        config = TiersConfig(name="tiers", **services.settings.get().sources_tiers.model_dump())
        status = "ok"
    last_ok = getattr(row, "last_ok_at", None)
    return IntegrationInfo(name=name, config=config, status=status,
                           last_ok_at=last_ok, last_error=(getattr(row, "last_error", None) or None))


@router.get("/api/integrations/{name}", response_model=IntegrationInfo)
def read_integration(name: IntegrationName, services: Annotated[IntegrationServices, Depends(get_services)]) -> IntegrationInfo:
    return _info(services, name)


def _put_alerts(services: IntegrationServices, config: AlertsConfig) -> None:
    feeds = [clean_https_url(feed) for feed in config.feeds]
    if any(feed is None for feed in feeds):
        raise HTTPException(status_code=422, detail="every feed must be a public https URL")
    store = IntegrationsStore(services.engine, services.clock)
    store.put("alerts", {"name": "alerts", "enabled": config.enabled, "feeds": feeds}, status="ok" if config.enabled else "off")


def _put_gmail(services: IntegrationServices, config: GmailConfig) -> None:
    store = IntegrationsStore(services.engine, services.clock)
    was = store.get("gmail")
    was_enabled = bool(was and was.config.get("enabled"))
    allow = [a.lower() for a in config.sender_allowlist]
    send = config.enabled and config.send_followups
    changed = send != bool(was and was.config.get("send_followups"))
    status = (("needs_reconnect" if changed else was.status) if was and config.enabled else "off")
    store.put("gmail", {"name": "gmail", "enabled": config.enabled, "sender_allowlist": allow,
                        "send_followups": send}, status=status)
    if not send:
        services.secrets.delete("gmail:followup_refresh_token")
    if was_enabled and not config.enabled:
        TaskQueue(services.engine, services.clock).enqueue(TaskKind.GMAIL_REVOKE.value, {})


def _put_tiers(services: IntegrationServices, config: TiersConfig) -> None:
    before = services.settings.get().sources_tiers
    patch = config.model_dump(exclude={"name"})
    services.settings.update_section("sources_tiers", patch)
    events = EventLog(services.engine, services.clock)
    for tier, enabled in patch.items():
        if getattr(before, tier) != enabled:
            events.add("tier_changed", "source_tier", tier, {"enabled": enabled})
    if any(patch[t] and not getattr(before, t) for t in _RISKY_TIERS):
        walls = WallLog(services.engine, services.clock)
        for source in SOURCES:
            walls.reset(source)


@router.put("/api/integrations/{name}", response_model=IntegrationInfo)
def write_integration(
    name: IntegrationName,
    config: Annotated[IntegrationConfig, Body()],
    services: Annotated[IntegrationServices, Depends(get_services)],
) -> IntegrationInfo:
    if config.name != name or name not in get_args(IntegrationName):
        raise HTTPException(status_code=422, detail="config.name must equal the path name")
    if isinstance(config, AlertsConfig):
        _put_alerts(services, config)
    elif isinstance(config, GmailConfig):
        _put_gmail(services, config)
    elif isinstance(config, ApolloConfig):
        services.settings.update_section("apollo", config.model_dump(exclude={"name"}))
    else:
        _put_tiers(services, config)
    return _info(services, name)
