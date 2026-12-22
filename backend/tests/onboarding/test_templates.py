"""Job-type templates (JSON in the package): schema, uniqueness, the 'other' placeholder, and no copy of upstream archetype text."""
from __future__ import annotations

from pathlib import Path

import json
import subprocess
import sys

import pytest

from contracts.api_models import JobTypeTemplate
from jhp.onboarding.templates import OTHER_ID, TemplateError, load_templates, template_catalog

TEMPLATE_DIR = Path(__file__).resolve().parents[2] / "jhp" / "onboarding" / "job_types"
GOOD = {
    "id": "x", "name": "X", "description": "d", "role_families": [], "target_titles": ["a"], "include_keywords": [],
    "exclude_keywords": [], "gates": {}, "source_families": [],
}
EXPECTED_IDS = {"ai-ml", "software", "data", "product", "design", "marketing", "finance"}
# Archetype names of the upstream projects this product must not copy (templates are written fresh).
UPSTREAM_ARCHETYPE_PHRASES = ("llmops", "agentic / automation", "ai forward deployed", "solutions architect (ai)")


def test_schema_every_file_validates():
    specs = load_templates(TEMPLATE_DIR)
    assert {s.id for s in specs} == EXPECTED_IDS
    for spec in specs:
        JobTypeTemplate.model_validate(spec.public().model_dump())


def test_default_template_is_ai_ml_and_first():
    assert load_templates(TEMPLATE_DIR)[0].id == "ai-ml"


def test_every_template_proposes_titles_gates_and_source_families():
    for spec in load_templates(TEMPLATE_DIR):
        assert spec.target_titles and spec.include_keywords
        assert spec.gates, spec.id
        assert spec.source_families, spec.id


def test_file_name_matches_id(tmp_path):
    (tmp_path / "wrong.json").write_text(json.dumps({**GOOD, "id": "other-name"}), encoding="utf-8")
    with pytest.raises(TemplateError):
        load_templates(tmp_path)


def test_unknown_key_rejected(tmp_path):
    (tmp_path / "x.json").write_text(json.dumps({**GOOD, "id": "x", "surprise": 1}), encoding="utf-8")
    with pytest.raises(TemplateError):
        load_templates(tmp_path)


def test_no_upstream_archetype_copy():
    for path in TEMPLATE_DIR.glob("*.json"):
        text = path.read_text(encoding="utf-8").lower()
        for phrase in UPSTREAM_ARCHETYPE_PHRASES:
            assert phrase not in text, f"{path.name} contains {phrase!r}"
        assert ("career" + "-ops") not in text


def test_malformed_json_is_a_template_error_without_content(tmp_path):
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(TemplateError) as err:
        load_templates(tmp_path)
    assert "not json" not in str(err.value)


def test_templates_ship_inside_the_package_the_image_copies():
    assert TEMPLATE_DIR.parent.name == "onboarding" and TEMPLATE_DIR.parents[2].name == "backend"


def test_api_and_templates_work_without_pyyaml_installed():
    """Regression: PyYAML is not in the image, and importing it at startup made the api container unhealthy."""
    backend = Path(__file__).resolve().parents[2]
    code = (
        f"import sys; sys.path.insert(0, {str(backend)!r}); sys.modules['yaml'] = None\n"
        "from jhp.api.app import create_app\n"
        "from jhp.onboarding.templates import template_catalog\n"
        "create_app(); assert len(template_catalog()) == 8\n"
    )
    done = subprocess.run([sys.executable, "-I", "-c", code], cwd=backend, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-500:]


def test_no_module_imports_yaml_at_runtime():
    package = Path(__file__).resolve().parents[2] / "jhp"
    for path in [*package.joinpath("onboarding").glob("*.py"), *package.joinpath("api", "routers").glob("*.py")]:
        assert "import yaml" not in path.read_text(encoding="utf-8"), path.name


def test_catalog_appends_other_placeholder_with_no_keywords():
    catalog = template_catalog(TEMPLATE_DIR)
    assert catalog[-1].id == OTHER_ID
    assert catalog[-1].target_titles == [] and catalog[-1].include_keywords == []
    assert [t.id for t in catalog[:-1]] == [s.id for s in load_templates(TEMPLATE_DIR)]
