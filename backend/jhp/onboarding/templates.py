"""Job-type templates: job_types/*.json inside this package, written fresh for this product.

They are JSON, and live in the package, so they ship in the image with `COPY backend/jhp` and need no YAML library
(PyYAML is not a runtime dependency: importing it at startup took the api down in the first CI run).

A template proposes title keywords, hard gates and source families. Nothing is applied to the profile
until the user reviews it (the wizard copies the values into the editable profile form).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated

from pydantic import Field, StringConstraints, ValidationError

from contracts.api_models import JobTypeTemplate

OTHER_ID = "other"
DEFAULT_TEMPLATE_ID = "ai-ml"
TEMPLATES_DIR_ENV = "JHP_TEMPLATES_DIR"
MAX_TEMPLATE_BYTES = 20_000

GateValue = str | int | float | bool | list[str]


class TemplateError(ValueError):
    """A template file is malformed. The message names the file, never its content."""


class TemplateSpec(JobTypeTemplate):
    """The file format: the public template plus the gates and source families the wizard applies."""

    gates: dict[Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,39}$")], GateValue] = Field(max_length=20)
    source_families: list[Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")]] = Field(max_length=10)

    def public(self) -> JobTypeTemplate:
        return JobTypeTemplate.model_validate({k: v for k, v in self.model_dump().items() if k in JobTypeTemplate.model_fields})


def default_templates_dir() -> Path:
    override = os.environ.get(TEMPLATES_DIR_ENV)
    return Path(override) if override else Path(__file__).resolve().parent / "job_types"


def _load_one(path: Path) -> TemplateSpec:
    if path.stat().st_size > MAX_TEMPLATE_BYTES:
        raise TemplateError(f"{path.name}: file too large")
    try:
        spec = TemplateSpec.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except (ValueError, ValidationError, UnicodeDecodeError) as exc:  # json.JSONDecodeError is a ValueError
        raise TemplateError(f"{path.name}: invalid template ({type(exc).__name__})") from None
    if path.stem != spec.id:
        raise TemplateError(f"{path.name}: file name must equal the template id")
    return spec


def load_templates(directory: Path | None = None) -> list[TemplateSpec]:
    """All templates, AI/ML first, the rest by id."""
    folder = directory or default_templates_dir()
    specs = [_load_one(path) for path in sorted(folder.glob("*.json"))]
    if len({s.id for s in specs}) != len(specs):
        raise TemplateError("duplicate template id")
    return sorted(specs, key=lambda s: (s.id != DEFAULT_TEMPLATE_ID, s.id))


def other_template() -> JobTypeTemplate:
    """The 'Other' choice: no keywords of its own; the user describes the role and reviews a proposal."""
    return JobTypeTemplate(
        id=OTHER_ID,
        name="Other",
        description="Describe the roles you want. The AI proposes keywords for you to edit and confirm.",
        role_families=[],
        target_titles=[],
        include_keywords=[],
        exclude_keywords=[],
        rubric_weights=None,
    )


def template_catalog(directory: Path | None = None) -> list[JobTypeTemplate]:
    """GET /api/templates: the file templates followed by the 'Other' placeholder."""
    return [*(spec.public() for spec in load_templates(directory)), other_template()]


def find_spec(template_id: str, directory: Path | None = None) -> TemplateSpec | None:
    return next((s for s in load_templates(directory) if s.id == template_id), None)
