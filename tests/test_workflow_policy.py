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


RELEASE_WORKFLOW = "release.yml"
GATE_JOB = "gate"
BUILD_JOB = "build-scan"
PUBLISH_JOB = "publish"
GATE_CONDITION = "needs.gate.outputs.has_dockerfile == 'true'"
# Allow-list of the exact permission map of every release job. Only `publish`
# may hold write access (packages, OIDC token, attestations); third-party
# scanners run in `build-scan`, which is read-only.
EXPECTED_JOB_PERMISSIONS = {
    GATE_JOB: {"contents": "read"},
    BUILD_JOB: {"contents": "read"},
    PUBLISH_JOB: {"contents": "read", "packages": "write", "id-token": "write", "attestations": "write"},
}
UNTRUSTED_RUN_EXPRESSIONS = ("${{ github.event.", "github.head_ref")
SCANNER_ACTIONS = re.compile(r"trivy|anchore/|syft|sbom-action", re.IGNORECASE)
# Any use of the secrets context other than the built-in GITHUB_TOKEN is forbidden.
FORBIDDEN_SECRETS_REFERENCE = re.compile(r"\bsecrets\b(?!\.GITHUB_TOKEN\b)")


def _as_list(value):
    if value is None:
        return []
    return [value] if isinstance(value, str) else list(value)


def _steps(job):
    return job.get("steps") or []


def _uses_of(step):
    return step.get("uses", "")


def _step_index(job, predicate):
    for index, step in enumerate(_steps(job)):
        if predicate(step):
            return index
    return None


def _release_trigger_violations(workflow):
    triggers = _triggers(workflow)
    if set(triggers) != {"push"}:
        return [f"triggers must be only push, got {sorted(triggers)}"]
    if triggers["push"] != {"tags": ["v*"]}:
        return [f"push must filter only on tags ['v*'], got {triggers['push']}"]
    return []


def _release_gating_violations(jobs):
    violations = []
    if set(jobs) != set(EXPECTED_JOB_PERMISSIONS):
        violations.append(f"jobs must be exactly {sorted(EXPECTED_JOB_PERMISSIONS)}, got {sorted(jobs)}")
    gate = jobs.get(GATE_JOB)
    if gate is None:
        return [*violations, f"missing {GATE_JOB} job"]
    if "has_dockerfile" not in (gate.get("outputs") or {}):
        violations.append("gate job must expose a has_dockerfile output")
    for job_id, job in jobs.items():
        if job_id == GATE_JOB:
            continue
        if GATE_JOB not in _as_list(job.get("needs")):
            violations.append(f"job {job_id} must need {GATE_JOB}")
        if str(job.get("if", "")).strip() != GATE_CONDITION:
            violations.append(f"job {job_id} must have if: {GATE_CONDITION}")
    if BUILD_JOB not in _as_list((jobs.get(PUBLISH_JOB) or {}).get("needs")):
        violations.append(f"{PUBLISH_JOB} job must need {BUILD_JOB}")
    return violations


def _release_permission_violations(workflow):
    violations = []
    if workflow.get("permissions") != {"contents": "read"}:
        violations.append(f"top-level permissions must be exactly contents: read, got {workflow.get('permissions')}")
    jobs = workflow.get("jobs") or {}
    for job_id, expected in EXPECTED_JOB_PERMISSIONS.items():
        if job_id in jobs and jobs[job_id].get("permissions") != expected:
            violations.append(f"job {job_id} permissions must be exactly {expected}, got {jobs[job_id].get('permissions')}")
    return violations


def _build_scan_violations(job):
    steps = _steps(job)
    violations = []
    if any(str((step.get("with") or {}).get("push", "")).lower() == "true" for step in steps):
        violations.append(f"job {BUILD_JOB} must not push images")
    trivy = [step for step in steps if "trivy-action" in _uses_of(step)]
    if not trivy:
        violations.append(f"job {BUILD_JOB} must run trivy-action")
    for step in trivy:
        options = step.get("with") or {}
        if str(options.get("cache", "")).lower() != "false":
            violations.append("trivy-action must set cache: 'false'")
        if str(options.get("exit-code")) != "1" or options.get("severity") != "HIGH,CRITICAL":
            violations.append("trivy-action must fail (exit-code 1) on HIGH,CRITICAL")
    return violations


def _digest_signing_violations(job):
    sign_lines = [
        line for step in _steps(job) for line in str(step.get("run", "")).splitlines() if "cosign sign" in line
    ]
    if not sign_lines:
        return [f"job {PUBLISH_JOB} must run cosign sign"]
    return [
        f"cosign sign must target the digest (@${{IMAGE_DIGEST}}), got: {line.strip()}"
        for line in sign_lines
        if "@${IMAGE_DIGEST}" not in line
    ]


def _publish_violations(job):
    steps = _steps(job)
    violations = []
    for step in steps:
        uses = _uses_of(step)
        if SCANNER_ACTIONS.search(uses):
            violations.append(f"job {PUBLISH_JOB} must not run scanner action {uses}")
        if "build-push-action" in uses:
            violations.append(f"job {PUBLISH_JOB} must not rebuild the image")
    verify = _step_index(job, lambda s: "sha256sum" in str(s.get("run", "")) and "--check" in str(s.get("run", "")))
    load = _step_index(job, lambda s: "docker load" in str(s.get("run", "")))
    login = _step_index(job, lambda s: "docker/login-action" in _uses_of(s))
    if verify is None:
        violations.append(f"job {PUBLISH_JOB} must verify the image checksum (sha256sum --check)")
    if load is None:
        violations.append(f"job {PUBLISH_JOB} must docker load the scanned image")
    if verify is not None and load is not None and verify > load:
        violations.append("checksum must be verified before docker load")
    if login is not None and load is not None and login < load:
        violations.append("GHCR login must come after docker load")
    for needed in ("actions/attest-build-provenance", "actions/attest-sbom"):
        if not any(needed in _uses_of(step) for step in steps):
            violations.append(f"job {PUBLISH_JOB} must run {needed}")
    return [*violations, *_digest_signing_violations(job)]


def _release_step_violations(jobs):
    violations = []
    for job_id, job in jobs.items():
        if "timeout-minutes" not in job:
            violations.append(f"job {job_id} has no timeout-minutes")
        for step in _steps(job):
            if _uses_of(step).startswith("actions/checkout@") and (step.get("with") or {}).get("persist-credentials") is not False:
                violations.append(f"job {job_id}: checkout must set persist-credentials: false")
            for expression in UNTRUSTED_RUN_EXPRESSIONS:
                if expression in step.get("run", ""):
                    violations.append(f"job {job_id}: {expression} inside a run step")
    if BUILD_JOB in jobs:
        violations += _build_scan_violations(jobs[BUILD_JOB])
    if PUBLISH_JOB in jobs:
        violations += _publish_violations(jobs[PUBLISH_JOB])
    return violations


def find_release_violations(workflow, raw_text):
    jobs = workflow.get("jobs") or {}
    violations = [
        *_release_trigger_violations(workflow),
        *_release_gating_violations(jobs),
        *_release_permission_violations(workflow),
        *_release_step_violations(jobs),
    ]
    violations += [
        f"forbidden secrets reference: {match.group(0)!r}" for match in FORBIDDEN_SECRETS_REFERENCE.finditer(raw_text)
    ]
    return violations


def _load_release(directory):
    path = directory / RELEASE_WORKFLOW
    assert path.is_file(), f"{RELEASE_WORKFLOW} not found in {directory}"
    return _load(path), path.read_text(encoding="utf-8")


def test_release_is_gated_on_dockerfile_and_uses_oidc():
    workflow, raw_text = _load_release(WORKFLOWS_DIR)

    violations = find_release_violations(workflow, raw_text)

    assert not violations, f"release workflow policy violations: {violations}"


GOOD_RELEASE = """name: release
on:
  push:
    tags: ["v*"]
permissions:
  contents: read
jobs:
  gate:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    permissions:
      contents: read
    outputs:
      has_dockerfile: ${{ steps.check.outputs.has_dockerfile }}
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          persist-credentials: false
      - id: check
        run: echo "has_dockerfile=false" >> "$GITHUB_OUTPUT"
  build-scan:
    needs: gate
    if: needs.gate.outputs.has_dockerfile == 'true'
    runs-on: ubuntu-latest
    timeout-minutes: 30
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          persist-credentials: false
      - uses: docker/build-push-action@c3c9e263c25d99ce0380d002d59b67737d91b0dc
        with:
          push: false
      - uses: aquasecurity/trivy-action@ed142fd0673e97e23eac54620cfb913e5ce36c25
        with:
          cache: "false"
          severity: HIGH,CRITICAL
          exit-code: "1"
      - uses: anchore/sbom-action@dfcb83b97731532d72be422cbc51ee64adb6fd56
  publish:
    needs: [gate, build-scan]
    if: needs.gate.outputs.has_dockerfile == 'true'
    runs-on: ubuntu-latest
    timeout-minutes: 15
    permissions:
      contents: read
      packages: write
      id-token: write
      attestations: write
    steps:
      - name: Verify image checksum
        run: echo "${EXPECTED}  image.tar" | sha256sum --check --strict -
      - name: Load image
        run: docker load --input image.tar
      - uses: docker/login-action@8aa5831fb8d48d8f76594c7ddde61ae58019f550
        with:
          password: ${{ secrets.GITHUB_TOKEN }}
      - uses: actions/attest-build-provenance@4d101475d8b20a2381f78447822ac1eab6504dd8
      - uses: actions/attest-sbom@c604332985a26aa8cf1bdc465b92731239ec6b9e
      - name: Sign
        run: cosign sign --yes "${IMAGE_NAME}@${IMAGE_DIGEST}"
"""


def _release_violations_for(tmp_path, text):
    (tmp_path / RELEASE_WORKFLOW).write_text(text, encoding="utf-8")
    workflow, raw_text = _load_release(tmp_path)
    return find_release_violations(workflow, raw_text)


def test_release_policy_accepts_a_compliant_sample(tmp_path):
    assert _release_violations_for(tmp_path, GOOD_RELEASE) == []


PUBLISH_PERMISSIONS = "      contents: read\n      packages: write\n"


@pytest.mark.parametrize(
    ("description", "old", "new", "expected"),
    [
        (
            "oidc permissions at top level",
            "permissions:\n  contents: read\njobs:",
            "permissions:\n  contents: read\n  id-token: write\njobs:",
            "top-level permissions",
        ),
        (
            "extra trigger",
            'on:\n  push:\n    tags: ["v*"]\n',
            'on:\n  push:\n    tags: ["v*"]\n  workflow_dispatch:\n',
            "triggers must be only push",
        ),
        ("branch push trigger", 'tags: ["v*"]', "branches: [main]", "push must filter only on tags"),
        ("ungated job", "    needs: gate\n", "", "must need gate"),
        (
            "wrong gate condition",
            "needs.gate.outputs.has_dockerfile == 'true'\n    runs-on: ubuntu-latest\n    timeout-minutes: 30",
            "hashFiles('Dockerfile') != ''\n    runs-on: ubuntu-latest\n    timeout-minutes: 30",
            "must have if",
        ),
        ("custom secret", "secrets.GITHUB_TOKEN", "secrets.REGISTRY_PASSWORD", "forbidden secrets reference"),
        ("toJSON secrets", "      - name: Sign", "      - run: echo ${{ toJSON(secrets) }}\n      - name: Sign", "forbidden secrets"),
        ("no timeout", "    timeout-minutes: 30\n", "", "no timeout-minutes"),
        (
            "persisted checkout credentials",
            "          persist-credentials: false\n      - uses: docker/build-push-action",
            "          persist-credentials: true\n      - uses: docker/build-push-action",
            "persist-credentials",
        ),
        (
            "event expression in run",
            'run: echo "${EXPECTED}  image.tar"',
            'run: echo "${{ github.event.head_commit.message }}  image.tar"',
            "github.event.",
        ),
        (
            "gate holds write",
            "    permissions:\n      contents: read\n    outputs:",
            "    permissions:\n      contents: read\n      packages: write\n    outputs:",
            "job gate permissions must be exactly",
        ),
        (
            "build-scan holds oidc",
            "    permissions:\n      contents: read\n    steps:\n      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1\n        with:\n          persist-credentials: false\n      - uses: docker/build-push-action",
            "    permissions:\n      contents: read\n      id-token: write\n    steps:\n      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1\n        with:\n          persist-credentials: false\n      - uses: docker/build-push-action",
            "job build-scan permissions must be exactly",
        ),
        ("publish gains contents write", PUBLISH_PERMISSIONS, "      contents: write\n      packages: write\n", "job publish permissions must be exactly"),
        ("publish loses attestations", "      attestations: write\n", "", "job publish permissions must be exactly"),
        (
            "scanner in publish",
            "      - name: Verify image checksum",
            "      - uses: aquasecurity/trivy-action@ed142fd0673e97e23eac54620cfb913e5ce36c25\n      - name: Verify image checksum",
            "must not run scanner action",
        ),
        (
            "syft in publish",
            "      - name: Verify image checksum",
            "      - uses: anchore/sbom-action@dfcb83b97731532d72be422cbc51ee64adb6fd56\n      - name: Verify image checksum",
            "must not run scanner action",
        ),
        (
            "publish skips checksum",
            "sha256sum --check --strict -",
            "cat",
            "must verify the image checksum",
        ),
        (
            "publish verifies after load",
            "      - name: Verify image checksum\n        run: echo \"${EXPECTED}  image.tar\" | sha256sum --check --strict -\n      - name: Load image\n        run: docker load --input image.tar\n",
            "      - name: Load image\n        run: docker load --input image.tar\n      - name: Verify image checksum\n        run: echo \"${EXPECTED}  image.tar\" | sha256sum --check --strict -\n",
            "verified before docker load",
        ),
        (
            "login before load",
            "      - name: Verify image checksum",
            "      - uses: docker/login-action@8aa5831fb8d48d8f76594c7ddde61ae58019f550\n      - name: Verify image checksum",
            "login must come after docker load",
        ),
        (
            "publish rebuilds",
            "      - name: Verify image checksum",
            "      - uses: docker/build-push-action@c3c9e263c25d99ce0380d002d59b67737d91b0dc\n      - name: Verify image checksum",
            "must not rebuild",
        ),
        ("sign by tag", "${IMAGE_NAME}@${IMAGE_DIGEST}", "${IMAGE_NAME}:${TAG}", "must target the digest"),
        ("no sbom attestation", "      - uses: actions/attest-sbom@c604332985a26aa8cf1bdc465b92731239ec6b9e\n", "", "actions/attest-sbom"),
        ("trivy cache on", 'cache: "false"', 'cache: "true"', "cache: 'false'"),
        ("trivy cache default", '          cache: "false"\n', "", "cache: 'false'"),
        ("trivy not failing", 'exit-code: "1"', 'exit-code: "0"', "exit-code 1"),
        ("build-scan pushes", "          push: false", "          push: true", "must not push images"),
    ],
)
def test_release_policy_flags_each_violation(tmp_path, description, old, new, expected):
    assert old in GOOD_RELEASE, f"sample drifted for case: {description}"

    violations = _release_violations_for(tmp_path, GOOD_RELEASE.replace(old, new, 1))

    assert any(expected in violation for violation in violations), (description, violations)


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
