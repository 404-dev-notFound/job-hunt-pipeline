"""Checks that the governance files exist and say what they must."""
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
OWNER = "404-dev-notFound"

REQUIRED_FILES = [
    "LICENSE",
    "README.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "CODE_OF_CONDUCT.md",
    ".github/CODEOWNERS",
    ".github/PULL_REQUEST_TEMPLATE.md",
    ".github/ISSUE_TEMPLATE/bug_report.yml",
    ".github/ISSUE_TEMPLATE/feature_request.yml",
    ".github/ISSUE_TEMPLATE/config.yml",
    ".github/dependabot.yml",
]

PROSE_FILES = ["README.md", "CONTRIBUTING.md", "SECURITY.md", "CODE_OF_CONDUCT.md"]

REQUIRED_CHECKS = [
    "test (3.12)",
    "test (3.x)",
    "lint",
    "gitleaks",
    "codeql",
    "semgrep",
    "dependency-review",
    "pip-audit",
    "workflow-lint",
    "repo-guard",
    "compose-policy",
    "compose-config",
    "hadolint",
    "container-build",
    "trivy-config",
    "frontend",
    "scanner",
    "extension",
    "notices",
]

EMAIL_PATTERN = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


def read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


@pytest.mark.parametrize("relative", REQUIRED_FILES)
def test_required_governance_files_exist(relative):
    assert (ROOT / relative).is_file(), f"missing {relative}"


def test_codeowners_assigns_everything_to_owner():
    assert f"* @{OWNER}" in read(".github/CODEOWNERS")


def test_license_is_mit():
    text = read("LICENSE")
    assert text.startswith("MIT License")
    assert f"Copyright (c) 2026 {OWNER}" in text
    assert "Permission is hereby granted, free of charge" in text
    assert 'THE SOFTWARE IS PROVIDED "AS IS"' in text


def test_dependabot_covers_ecosystems():
    config = yaml.safe_load(read(".github/dependabot.yml"))
    assert config["version"] == 2
    found = {(u["package-ecosystem"], u["directory"]): u for u in config["updates"]}
    expected = {
        ("pip", "/backend"),
        ("pip", "/"),  # requirements-dev.txt at the repository root
        ("github-actions", "/"),
        ("npm", "/frontend"),
        ("npm", "/scanner"),
        ("npm", "/extension"),
        ("docker", "/"),
        ("docker", "/scanner"),
        ("docker", "/render"),
        ("docker", "/edge"),
    }
    assert set(found) == expected
    for update in found.values():
        assert update["schedule"]["interval"] == "weekly"


def test_pr_template_has_no_personal_data_checkbox():
    text = read(".github/PULL_REQUEST_TEMPLATE.md").lower()
    checkboxes = [line for line in text.splitlines() if line.lstrip().startswith("- [ ]")]
    assert any("personal data" in line for line in checkboxes)
    assert any("secret" in line for line in checkboxes)


def test_readme_credits_career_ops_and_ai_job_search():
    text = read("README.md")
    assert "career-ops" in text
    assert "Santiago Fern\u00e1ndez de Valderrama" in text
    assert "https://github.com/career-ops-hq/career-ops" in text
    assert "ai-job-search" in text
    assert "Mads Lorentzen" in text
    assert "https://github.com/ai-job-search-dev/ai-job-search" in text
    assert "MIT" in text


def test_readme_states_early_status_and_no_auto_apply():
    text = read("README.md").lower()
    assert "early" in text
    assert "own ai key" in text
    assert "final click" in text


@pytest.mark.parametrize("relative", PROSE_FILES)
def test_prose_files_contain_no_email_address(relative):
    match = EMAIL_PATTERN.search(read(relative))
    assert match is None, f"{relative} contains an email address: {match and match.group(0)}"


def test_contributing_names_every_required_check():
    text = read("CONTRIBUTING.md")
    for check in REQUIRED_CHECKS:
        assert f"`{check}`" in text, f"CONTRIBUTING.md does not mention {check}"


def test_contributing_names_the_contrib_checks_as_not_required():
    required, optional = read("CONTRIBUTING.md").split("## Required checks", 1)[1].split("The tools in `contrib/`", 1)
    for check in ("contrib-linkedin-guest", "contrib-claude-bridge"):
        assert f"`{check}`" not in required
        assert f"`{check}`" in optional


def test_security_uses_private_vulnerability_reporting():
    text = read("SECURITY.md").lower()
    assert "private vulnerability reporting" in text
    assert "public issue" in text


@pytest.mark.parametrize("relative", [f for f in REQUIRED_FILES if f.endswith(".yml")])
def test_yaml_files_parse(relative):
    assert yaml.safe_load(read(relative)) is not None


def test_security_response_times_are_targets_not_guarantees():
    text = " ".join(read("SECURITY.md").lower().split())
    assert "targets" in text
    assert "not guarantees" in text
    assert "you can expect" not in text


def test_dependabot_entries_have_cooldown_of_at_least_seven_days():
    config = yaml.safe_load(read(".github/dependabot.yml"))
    for update in config["updates"]:
        cooldown = update.get("cooldown")
        name = f"{update['package-ecosystem']} {update['directory']}"
        assert cooldown is not None, f"{name} has no cooldown"
        assert cooldown["default-days"] >= 7, f"{name} cooldown is under 7 days"


def test_requirements_dev_pins_exact_versions():
    lines = [ln.strip() for ln in read("requirements-dev.txt").splitlines() if ln.strip() and not ln.startswith("#")]
    assert lines, "requirements-dev.txt is empty"
    for line in lines:
        assert re.fullmatch(r"[A-Za-z0-9_.-]+==\d+(\.\d+)*", line), f"dev requirement is not pinned: {line}"


def test_backend_requirements_have_no_vulnerable_floor():
    floors = {}
    for line in read("backend/requirements.txt").splitlines():
        match = re.match(r"([A-Za-z0-9_.-]+)>=([0-9.]+)", line.strip())
        if match:
            floors[match.group(1).lower()] = tuple(int(p) for p in match.group(2).split("."))
    # pytest < 9.0.3 (CVE-2025-71176) and pypdf < 6.21.4 carry known advisories.
    assert floors["pytest"] >= (9, 0, 3)
    assert floors["pypdf"] >= (6, 21, 4)
    assert "<9" not in read("backend/requirements.txt")


@pytest.mark.parametrize("relative", ["README.md", "CONTRIBUTING.md"])
def test_test_instructions_use_the_documented_commands(relative):
    text = read(relative)
    assert "pip install -r requirements-dev.txt -r backend/requirements.txt" in text
    assert "python -m pytest tests" in text
    assert 'python -m pytest -m "not slow"' in text  # slow tests need pdflatex
    assert "ruff check backend scripts tests" in text
    assert "pdflatex" in text


def test_issue_template_config_disables_blank_issues_and_routes_security_privately():
    config = yaml.safe_load(read(".github/ISSUE_TEMPLATE/config.yml"))
    assert config["blank_issues_enabled"] is False
    links = config["contact_links"]
    security = [link for link in links if "security" in link["name"].lower()]
    assert security, "no security contact link"
    assert security[0]["url"] == f"https://github.com/{OWNER}/job-hunt-pipeline/security/advisories/new"
    assert EMAIL_PATTERN.search(read(".github/ISSUE_TEMPLATE/config.yml")) is None
