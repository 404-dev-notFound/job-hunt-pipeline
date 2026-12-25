"""Policy tests for the release workflow, its version gate and the image names it shares with compose.yaml.

Every rule is checked twice: the real workflow has no violation, and a mutated copy of it has the expected one.
"""
import copy
import re
from pathlib import Path

import pytest
import yaml

import check_release

ROOT = Path(__file__).resolve().parent.parent
RELEASE = ROOT / ".github" / "workflows" / "release.yml"
GATE, BUILD, PUBLISH, PROMOTE = "gate", "build-scan", "publish", "promote"
READ_ONLY = {"contents": "read"}
# The exact permission map of every job. Scanners and builds run in read-only jobs.
EXPECTED_PERMISSIONS = {
    GATE: READ_ONLY,
    BUILD: READ_ONLY,
    PUBLISH: {"contents": "read", "packages": "write", "id-token": "write", "attestations": "write"},
    PROMOTE: {"packages": "write"},
}
EXPECTED_NEEDS = {GATE: set(), BUILD: {GATE}, PUBLISH: {GATE, BUILD}, PROMOTE: {GATE, PUBLISH}}
# Jobs that can write must refuse every event except a version tag push, so a manual run is always a dry run.
TAG_PUSH_ONLY = "github.event_name == 'push' && startsWith(github.ref, 'refs/tags/v')"
IMAGES = {"app", "edge", "scanner", "render"}
SCANNERS = re.compile(r"trivy|anchore/|syft|sbom-action", re.IGNORECASE)
FORBIDDEN_SECRETS = re.compile(r"\bsecrets\b(?!\.GITHUB_TOKEN\b)")
SBOM_NAME = "sbom.cdx.json"
SBOM_LIMIT = 16 * 1024 * 1024  # actions/attest refuses a larger file
PUSH_COMMANDS = ("docker push", "imagetools create", "cosign ")


def _triggers(workflow):
    return workflow.get(True, workflow.get("on"))  # YAML 1.1 reads a bare `on` as True


def _needs(job):
    needs = job.get("needs") or []
    return {needs} if isinstance(needs, str) else set(needs)


def _runs(job):
    return [str(step.get("run", "")) for step in job["steps"]]


def _uses(job):
    return [step.get("uses", "") for step in job["steps"]]


def _index(values, *parts):
    return next((i for i, value in enumerate(values) if all(part in value for part in parts)), None)


def _shape_violations(workflow):
    jobs = workflow["jobs"]
    found = []
    if _triggers(workflow) != {"push": {"tags": ["v*"]}, "workflow_dispatch": None}:
        found.append("triggers must be a v* tag push and an input-free workflow_dispatch")
    if workflow.get("permissions") != READ_ONLY:
        found.append("top-level permissions must be contents: read")
    if set(jobs) != set(EXPECTED_PERMISSIONS):
        return [*found, "unexpected set of jobs"]
    for name, job in jobs.items():
        if job.get("permissions") != EXPECTED_PERMISSIONS[name]:
            found.append(f"{name}: permissions")
        if _needs(job) != EXPECTED_NEEDS[name]:
            found.append(f"{name}: needs")
        if "timeout-minutes" not in job:
            found.append(f"{name}: no timeout")
        if "write" in EXPECTED_PERMISSIONS[name].values() and not str(job.get("if", "")).startswith(TAG_PUSH_ONLY):
            found.append(f"{name}: must run on a version tag push only")
        if any(token in str(job.get("if", "")) for token in ("||", "always()", "!cancelled()", "failure()")):
            found.append(f"{name}: condition can run after a failed or skipped job")
    if "needs.gate.outputs.prerelease == 'false'" not in str(jobs[PROMOTE].get("if")):
        found.append("promote: must skip pre-releases")
    for name in (BUILD, PUBLISH):
        if set(jobs[name]["strategy"]["matrix"]["image"]) != IMAGES:
            found.append(f"{name}: images")
    if set(jobs[BUILD]["strategy"]["matrix"]["arch"]) != {"amd64", "arm64"}:
        found.append("build-scan: architectures")
    return found


def _step_violations(name, job):
    found = []
    for step in job["steps"]:
        options = step.get("with") or {}
        if step.get("uses", "").startswith("actions/checkout@") and options.get("persist-credentials") is not False:
            found.append(f"{name}: checkout keeps credentials")
        if "${{" in str(step.get("run", "")):
            found.append(f"{name}: expression inside a run step")
    return found


def _build_violations(job):
    found = []
    builds = [step["with"] for step in job["steps"] if "build-push-action" in step.get("uses", "")]
    if len(builds) != 1 or builds[0].get("push") is not False or not str(builds[0].get("outputs")).startswith("type=docker,dest="):
        found.append("build-scan: must build once, into a tarball, without pushing")
    if any(command in run for run in _runs(job) for command in PUSH_COMMANDS) or _index(_uses(job), "login-action") is not None:
        found.append("build-scan: must not push or log in")
    scans = [step["with"] for step in job["steps"] if "trivy-action" in step.get("uses", "")]
    if not scans:
        found.append("build-scan: no Trivy scan")
    for options in scans:
        if options.get("cache") != "false" or options.get("exit-code") != "1" or options.get("severity") != "HIGH,CRITICAL":
            found.append("build-scan: Trivy must fail on HIGH,CRITICAL without a shared cache")
    return found + _sbom_violations(job)


def _sbom_violations(job):
    uses, runs = _uses(job), _runs(job)
    sbom = _index(uses, "anchore/sbom-action@")
    if sbom is None:
        return ["build-scan: no SBOM"]
    found = []
    options = job["steps"][sbom]["with"]
    if options.get("format") != "cyclonedx-json" or options.get("output-file") != "${{ env.SBOM_FILE }}":
        found.append("build-scan: the SBOM must be CycloneDX, in SBOM_FILE")
    if _index(runs, f"SBOM_FILE=${{RUNNER_TEMP}}/bundle/{SBOM_NAME}") is None:
        found.append(f"build-scan: SBOM_FILE must be {SBOM_NAME}")
    gate = _index(runs, '"$SBOM_FILE"', f'[ "$size" -gt {SBOM_LIMIT} ]', "exit 1")
    upload = _index(uses, "actions/upload-artifact@")
    if None in (gate, upload) or not sbom < gate < upload:
        found.append("build-scan: must fail on an SBOM over the attestation limit, before the upload")
    return found


def _publish_violations(job):
    runs, uses = _runs(job), _uses(job)
    found = [f"publish: runs {value}" for value in uses if "build-push-action" in value or "checkout@" in value
             or (SCANNERS.search(value) and "actions/attest-sbom@" not in value)]
    order = [_index(runs, "sha256sum --check"), _index(runs, "docker load"), _index(uses, "docker/login-action@"),
             _index(runs, "docker push"), _index(uses, "attest-build-provenance@"), _index(uses, "attest-sbom@"),
             _index(runs, "cosign sign")]
    if None in order or order != sorted(order):
        found.append("publish: must verify, load, log in, push, attest and sign, in this order")
    if _index(runs, "cosign sign", "@${IMAGE_DIGEST}") is None:
        found.append("publish: must sign by digest")
    attested = [step["with"].get("sbom-path") for step in job["steps"] if "attest-sbom@" in step.get("uses", "")]
    if attested != [f"${{{{ env.BUNDLES }}}}/release-${{{{ matrix.image }}}}-{arch}/{SBOM_NAME}" for arch in ("amd64", "arm64")]:
        found.append("publish: must attest the SBOM of each architecture")
    return found


def violations(workflow):
    found = _shape_violations(workflow)
    if "unexpected set of jobs" in found:
        return found
    for name, job in workflow["jobs"].items():
        found += _step_violations(name, job)
    found += _build_violations(workflow["jobs"][BUILD])
    found += _publish_violations(workflow["jobs"][PUBLISH])
    found += [f"secrets: {m.group(0)}" for m in FORBIDDEN_SECRETS.finditer(yaml.safe_dump(workflow))]
    return found


@pytest.fixture(scope="module")
def release():
    return yaml.safe_load(RELEASE.read_text(encoding="utf-8"))


def test_the_release_workflow_has_no_violation(release):
    assert violations(release) == []


def _step(workflow, job, part):
    return next(s for s in workflow["jobs"][job]["steps"] if part in s.get("uses", "") or part in str(s.get("run", "")))


def _swap(workflow, job, first, second):
    steps = workflow["jobs"][job]["steps"]
    a, b = steps.index(_step(workflow, job, first)), steps.index(_step(workflow, job, second))
    steps[a], steps[b] = steps[b], steps[a]


def _replace(workflow, job, part, old, new):
    step = _step(workflow, job, part)
    assert old in step["run"]
    step["run"] = step["run"].replace(old, new)


def _add_step(workflow, job, step):
    workflow["jobs"][job]["steps"].insert(0, step)


MUTATIONS = {
    "pull_request trigger": (lambda w: _triggers(w).update(pull_request=None), "triggers"),
    "branch push trigger": (lambda w: _triggers(w)["push"].update(branches=["main"]), "triggers"),
    "dispatch input": (lambda w: _triggers(w).update(workflow_dispatch={"inputs": {"push": {}}}), "triggers"),
    "top-level write": (lambda w: w["permissions"].update({"packages": "write"}), "top-level"),
    "gate writes": (lambda w: w["jobs"][GATE]["permissions"].update({"packages": "write"}), "gate: permissions"),
    "build holds oidc": (lambda w: w["jobs"][BUILD]["permissions"].update({"id-token": "write"}), "build-scan: permissions"),
    "publish writes contents": (lambda w: w["jobs"][PUBLISH]["permissions"].update(contents="write"), "publish: permissions"),
    "publish on dispatch": (lambda w: w["jobs"][PUBLISH].pop("if"), "publish: must run on a version tag"),
    "promote on dispatch": (lambda w: w["jobs"][PROMOTE].update({"if": "needs.gate.outputs.prerelease == 'false'"}),
                            "promote: must run on a version tag"),
    "promote for pre-releases": (lambda w: w["jobs"][PROMOTE].update({"if": TAG_PUSH_ONLY}), "skip pre-releases"),
    "publish after failure": (lambda w: w["jobs"][PUBLISH].update({"if": TAG_PUSH_ONLY + " || always()"}), "failed or skipped"),
    "publish without scan": (lambda w: w["jobs"][PUBLISH].update(needs=[GATE]), "publish: needs"),
    "no timeout": (lambda w: w["jobs"][BUILD].pop("timeout-minutes"), "no timeout"),
    "image missing": (lambda w: w["jobs"][PUBLISH]["strategy"]["matrix"].update(image=["app"]), "publish: images"),
    "architecture missing": (lambda w: w["jobs"][BUILD]["strategy"]["matrix"].update(arch=["amd64"]), "architectures"),
    "extra job": (lambda w: w["jobs"].update(extra={}), "unexpected set of jobs"),
    "credentials kept": (lambda w: _step(w, BUILD, "checkout@")["with"].pop("persist-credentials"), "keeps credentials"),
    "expression in run": (lambda w: _step(w, GATE, "merge-base").update(run="echo ${{ github.ref_name }}"), "expression inside"),
    "build pushes": (lambda w: _step(w, BUILD, "build-push-action")["with"].update(push=True), "without pushing"),
    "build logs in": (lambda w: _add_step(w, BUILD, {"uses": "docker/login-action@x"}), "must not push or log in"),
    "trivy passes": (lambda w: _step(w, BUILD, "trivy-action")["with"].update({"exit-code": "0"}), "Trivy must fail"),
    "trivy cached": (lambda w: _step(w, BUILD, "trivy-action")["with"].pop("cache"), "Trivy must fail"),
    "no sbom": (lambda w: _step(w, BUILD, "anchore/sbom-action").update(uses="x"), "no SBOM"),
    "spdx sbom": (lambda w: _step(w, BUILD, "anchore/sbom-action")["with"].update(format="spdx-json"), "must be CycloneDX"),
    "sbom elsewhere": (lambda w: _step(w, BUILD, "anchore/sbom-action")["with"].update({"output-file": "x"}), "must be CycloneDX"),
    "sbom renamed in build": (lambda w: _replace(w, BUILD, "SBOM_FILE=", SBOM_NAME, "sbom.json"), "SBOM_FILE must be"),
    "sbom renamed in publish": (lambda w: _step(w, PUBLISH, "attest-sbom@")["with"].update({"sbom-path": "sbom.json"}),
                                "attest the SBOM of each"),
    "no size gate": (lambda w: w["jobs"][BUILD]["steps"].remove(_step(w, BUILD, "$size")), "attestation limit"),
    "larger size gate": (lambda w: _replace(w, BUILD, "$size", str(SBOM_LIMIT), "99999999"), "attestation limit"),
    "size gate only warns": (lambda w: _replace(w, BUILD, "$size", "exit 1", "true"), "attestation limit"),
    "size gate after upload": (lambda w: _swap(w, BUILD, "$size", "upload-artifact@"), "attestation limit"),
    "publish rebuilds": (lambda w: _add_step(w, PUBLISH, {"uses": "docker/build-push-action@x"}), "publish: runs"),
    "publish scans": (lambda w: _add_step(w, PUBLISH, {"uses": "aquasecurity/trivy-action@x"}), "publish: runs"),
    "load before verify": (lambda w: _swap(w, PUBLISH, "docker load", "sha256sum --check"), "in this order"),
    "no provenance": (lambda w: _step(w, PUBLISH, "attest-build-provenance").update(uses="x"), "in this order"),
    "signs a tag": (lambda w: _step(w, PUBLISH, "cosign sign").update(run='cosign sign "$IMAGE_NAME:$VERSION"'), "by digest"),
    "other secret": (lambda w: _step(w, PUBLISH, "login-action")["with"].update(password="${{ secrets.PAT }}"), "secrets"),
}


@pytest.mark.parametrize("name", MUTATIONS)
def test_each_weakened_copy_is_rejected(release, name):
    mutate, expected = MUTATIONS[name]
    changed = copy.deepcopy(release)

    mutate(changed)

    assert any(expected in line for line in violations(changed)), violations(changed)


# --------------------------------------------------------------- names shared with compose.yaml


def test_compose_pulls_exactly_the_images_the_release_publishes(release):
    services = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))["services"]
    pulled = {service["image"] for service in services.values()}

    prefix = release["env"]["IMAGE_PREFIX"]
    assert prefix == prefix.lower()  # GHCR rejects upper case
    assert pulled == {f"{prefix}-{image}:${{JHP_VERSION:-latest}}" for image in IMAGES}


def test_each_image_is_built_from_the_context_compose_uses(release):
    services = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))["services"]
    contexts = {service["image"].rsplit(":$", 1)[0].rsplit("-", 1)[1]: service["build"]["context"] for service in services.values()}

    assert contexts == {"app": ".", **{image: f"./{image}" for image in IMAGES - {"app"}}}
    assert _step(release, BUILD, "build-push-action")["with"]["context"] == (
        "${{ matrix.image == 'app' && '.' || format('./{0}', matrix.image) }}"
    )


# --------------------------------------------------------------- scripts/check_release.py


@pytest.fixture
def tree(tmp_path):
    files = {
        "backend/jhp/__init__.py": '__version__ = "1.2.3"\n',
        "scanner/package.json": '{"version": "1.2.3"}',
        "CHANGELOG.md": "# Changelog\n\n## [1.2.3] - 2026-01-01\n",
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(
    ("tag", "output"),
    [
        ("v1.2.3", "version=1.2.3\nprerelease=false\n"),
        ("v1.2.3-rc.1", "version=1.2.3-rc.1\nprerelease=true\n"),
        ("--untagged", "version=1.2.3\nprerelease=false\n"),
    ],
)
def test_a_matching_tag_passes(tree, capsys, tag, output):
    assert check_release.main([tag, str(tree)]) == 0
    assert capsys.readouterr().out == output


@pytest.mark.parametrize("tag", ["1.2.3", "v1.2", "v01.2.3", "v1.2.3\nversion=9", "v1.2.3-", "v1.2.4"])
def test_a_wrong_tag_fails_and_prints_no_output(tree, capsys, tag):
    assert check_release.main([tag, str(tree)]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("backend/jhp/__init__.py", '__version__ = "1.2.2"\n'),
        ("scanner/package.json", '{"version": "1.2.2"}'),
        ("CHANGELOG.md", "# Changelog\n"),
    ],
)
def test_any_file_that_disagrees_fails(tree, name, text):
    (tree / name).write_text(text, encoding="utf-8")
    assert check_release.main(["v1.2.3", str(tree)]) == 1


def test_this_tree_is_consistent():
    assert check_release.main(["--untagged", str(ROOT)]) == 0
