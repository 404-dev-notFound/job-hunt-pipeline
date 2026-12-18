"""Job-type templates: schema, uniqueness, the 'other' placeholder, and no copy of upstream archetype text."""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from contracts.api_models import JobTypeTemplate
from jhp.onboarding.templates import OTHER_ID, TemplateError, load_templates, template_catalog

TEMPLATE_DIR = Path(__file__).resolve().parents[3] / "templates" / "job-types"
EXPECTED_IDS = {"ai-ml", "software", "data", "product", "design", "marketing", "finance"}
# Archetype names of the upstream projects this product must not copy (templates are written fresh).
UPSTREAM_ARCHETYPE_PHRASES = ("llmops", "agentic / automation", "ai forward deployed", "solutions architect (ai)")


def test_yaml_schema_every_file_validates():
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
    (tmp_path / "wrong.yml").write_text(
        "id: other-name\nname: X\ndescription: d\nrole_families: []\ntarget_titles: [a]\n"
        "include_keywords: []\nexclude_keywords: []\ngates: {}\nsource_families: []\n",
        encoding="utf-8",
    )
    with pytest.raises(TemplateError):
        load_templates(tmp_path)


def test_unknown_key_rejected(tmp_path):
    (tmp_path / "x.yml").write_text(
        "id: x\nname: X\ndescription: d\nrole_families: []\ntarget_titles: [a]\ninclude_keywords: []\n"
        "exclude_keywords: []\ngates: {}\nsource_families: []\nsurprise: 1\n",
        encoding="utf-8",
    )
    with pytest.raises(TemplateError):
        load_templates(tmp_path)


def test_no_upstream_archetype_copy():
    for path in TEMPLATE_DIR.glob("*.yml"):
        text = path.read_text(encoding="utf-8").lower()
        for phrase in UPSTREAM_ARCHETYPE_PHRASES:
            assert phrase not in text, f"{path.name} contains {phrase!r}"
        assert ("career" + "-ops") not in text


def test_files_are_plain_data_not_executable_yaml():
    for path in TEMPLATE_DIR.glob("*.yml"):
        text = path.read_text(encoding="utf-8")
        assert "!!" not in text
        assert isinstance(yaml.safe_load(text), dict)


def test_catalog_appends_other_placeholder_with_no_keywords():
    catalog = template_catalog(TEMPLATE_DIR)
    assert catalog[-1].id == OTHER_ID
    assert catalog[-1].target_titles == [] and catalog[-1].include_keywords == []
    assert [t.id for t in catalog[:-1]] == [s.id for s in load_templates(TEMPLATE_DIR)]
