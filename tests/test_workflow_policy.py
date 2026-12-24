"""Policy tests for GitHub Actions workflows (supply-chain and least privilege)."""

import re
from pathlib import Path

import pytest
import yaml

WORKFLOWS_DIR = Path(__file__).resolve().parent.parent / ".github" / "workflows"
SHA_PIN = re.compile(r"@[0-9a-f]{40}$")
EXPECTED_JOB_NAMES = {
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
    "contrib-linkedin-guest",
    "contrib-claude-bridge",
    "notices",
}
# The only write permission allowed on a pull_request-triggered workflow.
ALLOWED_PR_WRITES = {("codeql.yml", "security-events")}


def _workflow_files(directory=WORKFLOWS_DIR):
    # GitHub runs both extensions, so the policy checks must cover both.
    return sorted([*directory.glob("*.yml"), *directory.glob("*.yaml")])


def _load(path):
    with path.open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def _triggers(workflow):
    # PyYAML (YAML 1.1) parses the bare key `on` as boolean True.
    triggers = workflow.get(True, workflow.get("on"))
    if isinstance(triggers, str):
        return {triggers: None}
    if isinstance(triggers, list):
        return {name: None for name in triggers}
    return triggers or {}


def _permission_blocks(workflow):
    """Yield (scope, permissions) for the top level and every job."""
    yield "top-level", workflow.get("permissions")
    for job_id, job in (workflow.get("jobs") or {}).items():
        yield f"job {job_id}", job.get("permissions")


def _expand_matrix_names(job):
    name = job.get("name")
    if not name:
        return set()
    python_versions = (job.get("strategy") or {}).get("matrix", {}).get("python")
    if python_versions and "${{ matrix.python }}" in name:
        return {name.replace("${{ matrix.python }}", str(v)) for v in python_versions}
    return {name}


def _load_workflows(directory=WORKFLOWS_DIR):
    return [(path, _load(path)) for path in _workflow_files(directory)]


@pytest.fixture(scope="module")
def workflows():
    loaded = _load_workflows()
    assert loaded, f"no workflows found in {WORKFLOWS_DIR}"
    return loaded


def _uses_values(workflow):
    for job in (workflow.get("jobs") or {}).values():
        if "uses" in job:
            yield job["uses"]
        for step in job.get("steps") or []:
            if "uses" in step:
                yield step["uses"]


def find_unpinned_actions(workflows):
    return [
        f"{path.name}: {uses}"
        for path, workflow in workflows
        for uses in _uses_values(workflow)
        if not uses.startswith("./") and not SHA_PIN.search(uses)
    ]


def find_missing_top_level_permissions(workflows):
    return [path.name for path, workflow in workflows if "permissions" not in workflow]


def find_pull_request_target(workflows):
    return [path.name for path, workflow in workflows if "pull_request_target" in _triggers(workflow)]


def find_pull_request_writes(workflows):
    offenders = []
    for path, workflow in workflows:
        if "pull_request" not in _triggers(workflow):
            continue
        for scope, permissions in _permission_blocks(workflow):
            if isinstance(permissions, str):
                if permissions == "write-all":
                    offenders.append(f"{path.name} {scope}: {permissions}")
                continue
            for name, level in (permissions or {}).items():
                if level == "write" and (path.name, name) not in ALLOWED_PR_WRITES:
                    offenders.append(f"{path.name} {scope}: {name}: write")
    return offenders


def test_every_action_is_pinned_to_a_sha(workflows):
    unpinned = find_unpinned_actions(workflows)
    assert not unpinned, f"actions not pinned to a 40-char commit SHA: {unpinned}"


def test_every_workflow_declares_top_level_permissions(workflows):
    missing = find_missing_top_level_permissions(workflows)
    assert not missing, f"workflows without top-level permissions: {missing}"


def test_no_workflow_uses_pull_request_target(workflows):
    offenders = find_pull_request_target(workflows)
    assert not offenders, f"pull_request_target is forbidden: {offenders}"


def test_no_workflow_grants_write_on_pull_request_events(workflows):
    offenders = find_pull_request_writes(workflows)
    assert not offenders, f"write permissions on pull_request workflows: {offenders}"


def test_expected_jobs_exist(workflows):
    names = set()
    for _, workflow in workflows:
        for job in (workflow.get("jobs") or {}).values():
            names |= _expand_matrix_names(job)
    missing = EXPECTED_JOB_NAMES - names
    assert not missing, f"missing required job names: {sorted(missing)}"


def test_workflow_files_use_yml_extension():
    yaml_files = sorted(p.name for p in WORKFLOWS_DIR.glob("*.yaml"))
    assert not yaml_files, f"use the .yml extension for workflows: {yaml_files}"


EVIL_WORKFLOW = """name: evil
on:
  pull_request:
  pull_request_target:
permissions: write-all
jobs:
  evil:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
"""


@pytest.mark.parametrize("extension", [".yml", ".yaml"])
def test_policy_checks_flag_a_bad_workflow_with_either_extension(tmp_path, extension):
    (tmp_path / f"evil{extension}").write_text(EVIL_WORKFLOW, encoding="utf-8")

    loaded = _load_workflows(tmp_path)

    assert [path.name for path, _ in loaded] == [f"evil{extension}"]
    assert find_unpinned_actions(loaded)
    assert find_pull_request_target(loaded)
    assert find_pull_request_writes(loaded)


def test_missing_top_level_permissions_is_flagged(tmp_path):
    bare = "name: bare\non: push\njobs: {}\n"
    (tmp_path / "bare.yaml").write_text(bare, encoding="utf-8")

    assert find_missing_top_level_permissions(_load_workflows(tmp_path)) == ["bare.yaml"]


# ------------------------------------------------- secrets and codeql workflows


def _single_job_steps(filename, job_id):
    workflow = _load(WORKFLOWS_DIR / filename)
    return workflow["jobs"][job_id]["steps"]


def _step_using(steps, prefix):
    matches = [s for s in steps if s.get("uses", "").startswith(prefix)]
    assert len(matches) == 1, f"expected exactly one step using {prefix}"
    return matches[0]


def test_gitleaks_binary_version_is_pinned_to_an_explicit_release():
    # Unset, the action uses its own built-in default (8.24.3); "latest" fetches the newest
    # release. Require an explicit numeric version so the scanner only changes on purpose.
    step = _step_using(_single_job_steps("secrets.yml", "gitleaks"), "gitleaks/gitleaks-action@")
    version = str(step.get("env", {}).get("GITLEAKS_VERSION", ""))
    assert re.fullmatch(r"\d+\.\d+\.\d+", version), f"GITLEAKS_VERSION must be numeric, got {version!r}"


def test_gitleaks_keeps_comments_off_full_history_and_read_only_permissions():
    workflow = _load(WORKFLOWS_DIR / "secrets.yml")
    steps = workflow["jobs"]["gitleaks"]["steps"]
    assert _step_using(steps, "actions/checkout@")["with"]["fetch-depth"] == 0
    assert str(_step_using(steps, "gitleaks/gitleaks-action@")["env"]["GITLEAKS_ENABLE_COMMENTS"]).lower() == "false"
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["jobs"]["gitleaks"]["permissions"] == {"contents": "read", "pull-requests": "read"}
    assert {"schedule", "workflow_dispatch", "pull_request"} <= set(_triggers(workflow))


def _codeql_languages():
    init = _step_using(_single_job_steps("codeql.yml", "codeql"), "github/codeql-action/init@")
    return {lang.strip() for lang in str(init["with"]["languages"]).split(",")}


def test_codeql_analyzes_python_and_javascript_typescript():
    # backend/dashboard/static/app.js is real JavaScript that renders data into the DOM.
    assert _codeql_languages() == {"python", "javascript-typescript"}


def test_codeql_analyze_sets_no_fixed_category():
    # A fixed category would make both languages overwrite each other's results.
    analyze = _step_using(_single_job_steps("codeql.yml", "codeql"), "github/codeql-action/analyze@")
    assert "category" not in (analyze.get("with") or {})


def test_codeql_job_is_named_codeql_and_writes_only_security_events():
    workflow = _load(WORKFLOWS_DIR / "codeql.yml")
    job = workflow["jobs"]["codeql"]
    assert job["name"] == "codeql"
    assert workflow["permissions"] == {"contents": "read"}
    writes = {name for name, level in job["permissions"].items() if level == "write"}
    assert writes == {"security-events"}
