"""Output schemas and strict validation of model output against the contract models."""
from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, ValidationError

MAX_OUTPUT_CHARS = 200_000
MAX_ISSUES = 12
MAX_ISSUES_CHARS = 400
UNKNOWN_FIELD = "<extra field>"


def json_schema_for(model: type[BaseModel]) -> dict[str, Any]:
    """The model's JSON schema, as sent to providers (provider adapters adapt it further)."""
    return model.model_json_schema()


def field_names(model: type[BaseModel]) -> frozenset[str]:
    """Every property name the contract model (and its nested models) declares."""
    names: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            props = node.get("properties")
            if isinstance(props, dict):
                names.update(k for k in props if isinstance(k, str))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(json_schema_for(model))
    return frozenset(names)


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
    """Declared field paths and error kinds only, capped. Key names and values from the output are never
    echoed: a posting-influenced reply must not be able to write into the (trusted) repair turn."""
    try:
        data = json.loads(text.strip())
    except ValueError:
        return "the reply was not valid JSON"
    try:
        model.model_validate(data)
    except ValidationError as exc:
        known = field_names(model)
        issues: set[str] = set()
        for error in exc.errors():
            path = ".".join(str(p) if isinstance(p, int) or p in known else UNKNOWN_FIELD for p in error["loc"])
            issues.add(f"{path}: {error['type']}")
        return "; ".join(sorted(issues)[:MAX_ISSUES])[:MAX_ISSUES_CHARS]
    return "the reply did not match the schema"
