"""JSON Schemas generated from contracts.models for the non-Python sides (scanner, extension, contrib, render).

The committed files must equal what this module generates (tested), so Node/TS
code can validate with ajv against exactly the pydantic contract.

Regenerate after a contract change:  python -m contracts.jsonschemas
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from pydantic.json_schema import models_json_schema

from contracts import CONTRACT_VERSION, models

CONTRACTS_DIR = Path(__file__).resolve().parent
DIALECT = "https://json-schema.org/draft/2020-12/schema"

SCHEMA_FILES: dict[str, tuple[str, tuple[type[BaseModel], ...]]] = {
    "scanner.schema.json": (
        "Scanner <-> worker protocol (A5): POST /v1/scan request and NDJSON lines, fetch-posting, liveness, providers",
        (
            models.ScanRequest,
            models.ScannerJobLine,
            models.SourceResultLine,
            models.ScannerNetLine,
            models.SummaryLine,
            models.FetchPostingRequest,
            models.FetchPostingResponse,
            models.LivenessRequest,
            models.LivenessResponse,
            models.ProviderInfo,
        ),
    ),
    "ingest.schema.json": (
        "Click-to-save / contrib ingest API (A6): POST /api/ingest/v1/postings and /events",
        (models.IngestPosting, models.IngestEvent, models.IngestResponse, models.ErrorList, models.RetryAfter),
    ),
    "render-spool.schema.json": (
        "Render spool protocol (A7): request.json and result.json",
        (models.RenderRequest, models.RenderResult),
    ),
}

# Extra union definitions (discriminated by "type") that Node code validates one NDJSON line against.
UNIONS: dict[str, dict[str, tuple[str, ...]]] = {
    "scanner.schema.json": {"ScannerLine": ("ScannerJobLine", "SourceResultLine", "ScannerNetLine", "SummaryLine")},
}

LIMITS: dict[str, dict[str, int]] = {
    "scanner.schema.json": {"x-max-ndjson-line-bytes": models.MAX_NDJSON_LINE_BYTES},
    "ingest.schema.json": {"x-max-body-bytes": models.MAX_INGEST_BODY_BYTES},
    "render-spool.schema.json": {"x-max-input-bytes": models.MAX_RENDER_INPUT_BYTES},
}


def build(filename: str) -> dict[str, Any]:
    title, contract_models = SCHEMA_FILES[filename]
    _, schema = models_json_schema([(m, "validation") for m in contract_models], ref_template="#/$defs/{model}")
    defs = dict(schema.get("$defs", {}))
    for union, members in UNIONS.get(filename, {}).items():
        defs[union] = {
            "oneOf": [{"$ref": f"#/$defs/{m}"} for m in members],
            "discriminator": {"propertyName": "type"},
        }
    return {
        "$schema": DIALECT,
        "$id": f"https://example.com/jhp/contracts/{filename}",
        "title": title,
        "x-contract-version": CONTRACT_VERSION,
        **LIMITS[filename],
        "$defs": defs,
    }


def render(filename: str) -> str:
    return json.dumps(build(filename), indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def main() -> int:
    for filename in SCHEMA_FILES:
        (CONTRACTS_DIR / filename).write_text(render(filename), encoding="utf-8", newline="\n")
        sys.stdout.write(f"wrote {filename}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
