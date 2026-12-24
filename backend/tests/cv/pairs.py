"""Test helper: the parse_cv output carries fact data as [{key, value}] pairs (contracts.llm_outputs)."""
from __future__ import annotations

from typing import Any


def pairs(data: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"key": key, "value": value} for key, value in data.items()]
