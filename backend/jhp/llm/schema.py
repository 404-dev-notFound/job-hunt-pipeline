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


# Structured-output limits of the Anthropic API (per request): at most 16 union-type and 24 optional parameters.
MAX_UNION_PARAMS = 16
MAX_OPTIONAL_PARAMS = 24


def provider_schema(model: type[BaseModel]) -> dict[str, Any]:
    """The schema as the Anthropic adapter sends it (after the SDK's transform_schema)."""
    from anthropic import transform_schema

    return transform_schema(json_schema_for(model))


def schema_complexity(schema: dict[str, Any]) -> dict[str, int]:
    """Counts union-type and optional parameters with $refs expanded at every use (how the API counts them)."""
    defs: dict[str, Any] = schema.get("$defs", {})
    stats = {"union": 0, "optional": 0}

    def walk(node: Any, depth: int = 0) -> None:
        if depth > 40:
            raise ValueError("schema nesting too deep")
        if isinstance(node, list):
            for item in node:
                walk(item, depth + 1)
            return
        if not isinstance(node, dict):
            return
        if "$ref" in node:
            walk(defs[node["$ref"].rsplit("/", 1)[-1]], depth + 1)
            return
        if "anyOf" in node or isinstance(node.get("type"), list):
            stats["union"] += 1
        props = node.get("properties")
        if isinstance(props, dict):
            stats["optional"] += len([k for k in props if k not in set(node.get("required", []))])
            for value in props.values():
                walk(value, depth + 1)
        for key, value in node.items():
            if key not in ("properties", "$defs"):
                walk(value, depth + 1)

    walk({k: v for k, v in schema.items() if k != "$defs"})
    return stats


def empty_object_schemas(schema: dict[str, Any]) -> int:
    """Number of object schemas that declare no properties: the API lets the model return only {} for them."""
    defs: dict[str, Any] = schema.get("$defs", {})
    count = 0

    def walk(node: Any, depth: int = 0) -> None:
        nonlocal count
        if depth > 40:
            raise ValueError("schema nesting too deep")
        if isinstance(node, list):
            for item in node:
                walk(item, depth + 1)
        elif isinstance(node, dict):
            if "$ref" in node:
                walk(defs[node["$ref"].rsplit("/", 1)[-1]], depth + 1)
                return
            if node.get("type") == "object" and not node.get("properties"):
                count += 1
            for key, value in node.items():
                if key != "$defs":
                    walk(value, depth + 1)

    walk({k: v for k, v in schema.items() if k != "$defs"})
    return count
