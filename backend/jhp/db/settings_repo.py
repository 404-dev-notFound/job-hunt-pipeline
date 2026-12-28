"""SettingsRepo over the single-row `settings` table (contracts.ports.SettingsRepo)."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, insert, select, update

from contracts import tables
from contracts.models import Settings, SettingsUpdate
from jhp.db._time import parse_ts, to_text, utc_now
from jhp.db.engine import read_connection, write_transaction

JSON_SECTIONS = ("wizard", "ai", "apollo", "sources_tiers", "ui")
MAX_SECTION_BYTES = 64 * 1024


class SettingsError(ValueError):
    """The patch does not produce a valid Settings row."""


def _row_to_settings(row) -> Settings:
    if row is None:
        return Settings()
    data: dict[str, Any] = {
        "privacy_ack_version": row.privacy_ack_version,
        "ack_at": parse_ts(row.ack_at),
    }
    for section in JSON_SECTIONS:
        data[section] = json.loads(getattr(row, section) or "{}")
    return Settings.model_validate(data)


def _dump(settings: Settings) -> dict[str, Any]:
    values: dict[str, Any] = {
        "privacy_ack_version": settings.privacy_ack_version,
        "ack_at": to_text(settings.ack_at) if settings.ack_at else None,
    }
    for section in JSON_SECTIONS:
        text = json.dumps(getattr(settings, section).model_dump(mode="json")
                          if hasattr(getattr(settings, section), "model_dump") else getattr(settings, section),
                          separators=(",", ":"), sort_keys=True)
        if len(text.encode("utf-8")) > MAX_SECTION_BYTES:
            raise SettingsError(f"settings.{section} is larger than {MAX_SECTION_BYTES} bytes")
        values[section] = text
    return values


class SqlSettingsRepo:
    def __init__(self, engine: Engine, now=utc_now) -> None:
        self._engine = engine
        self._now = now

    def get(self) -> Settings:
        with read_connection(self._engine) as conn:
            return _row_to_settings(conn.execute(select(tables.settings).where(tables.settings.c.id == 1)).first())

    def update_section(self, section: str, patch: dict[str, Any]) -> Settings:
        """Merge `patch` into one section, validate the whole row, write it. 'privacy' = the ack fields."""
        with write_transaction(self._engine) as conn:
            row = conn.execute(select(tables.settings).where(tables.settings.c.id == 1)).first()
            current = _row_to_settings(row).model_dump(mode="json")
            if section == "privacy":
                allowed = {"privacy_ack_version", "ack_at"}
                if set(patch) - allowed:
                    raise SettingsError("privacy section accepts privacy_ack_version and ack_at only")
                merged = {**current, **patch}
            elif section in JSON_SECTIONS:
                merged = {**current, section: {**current[section], **patch}}
            else:
                raise SettingsError(f"unknown settings section {section!r}")
            updated = self._validate(merged)
            self._write(conn, row is not None, updated)
            return updated

    def replace_from_user(self, body: SettingsUpdate) -> Settings:
        """PUT /api/settings: replace the user-owned fields; wizard, ack_at and ai.status stay server-owned."""
        with write_transaction(self._engine) as conn:
            row = conn.execute(select(tables.settings).where(tables.settings.c.id == 1)).first()
            current = _row_to_settings(row)
            ai = body.ai.model_dump(mode="json")
            # A key tested for another provider says nothing about the new one.
            same_provider = body.ai.provider == current.ai.provider
            if body.ai.provider == "openai_compatible":
                same_provider = same_provider and (
                    body.ai.compatible_base_url, body.ai.compatible_model
                ) == (current.ai.compatible_base_url, current.ai.compatible_model)
            ai["status"] = current.ai.status if same_provider else "untested"
            ack_version = body.privacy_ack_version
            ack_at = current.ack_at if ack_version == current.privacy_ack_version else (
                self._now().replace(microsecond=0) if ack_version else None)
            updated = self._validate({
                "privacy_ack_version": ack_version,
                "ack_at": ack_at.isoformat() if isinstance(ack_at, datetime) else None,
                "wizard": current.wizard.model_dump(mode="json"),
                "ai": ai,
                "apollo": body.apollo.model_dump(mode="json"),
                "sources_tiers": body.sources_tiers.model_dump(mode="json"),
                "ui": body.ui,
            })
            self._write(conn, row is not None, updated)
            return updated

    @staticmethod
    def _validate(data: dict[str, Any]) -> Settings:
        try:
            return Settings.model_validate(data)
        except ValueError as exc:
            raise SettingsError("settings failed validation") from exc

    @staticmethod
    def _write(conn, exists: bool, settings: Settings) -> None:
        values = _dump(settings)
        if exists:
            conn.execute(update(tables.settings).where(tables.settings.c.id == 1).values(**values))
        else:
            conn.execute(insert(tables.settings).values(id=1, **values))
