"""Output schemas and strict validation of model output against the contract models."""
from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, ValidationError

MAX_OUTPUT_CHARS = 200_000


def json_schema_for(model: type[BaseModel]) -> dict[str, Any]:
    """The model's JSON schema, as sent to providers (provider adapters adapt it further)."""
    return model.model_json_schema()


def parse_output(text: str, model: type[BaseModel]) -> dict[str, Any] | None:
    """Parse and validate model output; None means invalid (the caller repairs once, then fails closed)."""
    if not text or len(text) > MAX_OUTPUT_CHARS:
        return None
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.strip("`").removeprefix("json").strip()
    try:
        instance = model.model_validate(json.loads(stripped))
    except (ValueError, ValidationError):
        return None
    return instance.model_dump(mode="json")


def violation_summary(text: str, model: type[BaseModel]) -> str:
    """Field paths and error kinds only; never values, so posting-derived output cannot ride into a prompt."""
    try:
        data = json.loads(text.strip())
    except ValueError:
        return "the reply was not valid JSON"
    try:
        model.model_validate(data)
    except ValidationError as exc:
        issues = sorted({f"{'.'.join(str(p) for p in e['loc'])}: {e['type']}" for e in exc.errors()})[:12]
        return "; ".join(issues)
    return "the reply did not match the schema"
