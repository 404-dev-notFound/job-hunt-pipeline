"""Manage the GitHub repository settings and rulesets as code.

Usage:
    python scripts/apply_repo_settings.py apply OWNER/REPO [--dry-run]
    python scripts/apply_repo_settings.py check OWNER/REPO

`apply` pushes the desired settings with `gh api`; with --dry-run it only
prints the payloads and makes no GitHub call at all. `check` reads the live
settings (GET requests only) and prints every difference from the desired
state. Exit status is 0 when everything matches and 1 on any difference or
error: `check` fails closed, so an unreadable setting is a difference, never
silent success.

All GitHub access goes through one runner, `run_gh(method, endpoint, body)`,
so tests substitute a fake. Field and endpoint names follow the GitHub REST
docs (API version 2022-11-28): rulesets, actions/permissions (+ selected-actions, workflow, fork-pr-contributor-approval),
security_and_analysis, private-vulnerability-reporting, automated-security-fixes,
vulnerability-alerts, code-scanning/default-setup (read-only).

Order matters in `apply`: the rulesets are written first, so a later call that
GitHub rejects can never leave the default branch unprotected.
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from typing import Any

API_VERSION = "2022-11-28"
GH_TIMEOUT_SECONDS = 60
WRITE_METHODS = frozenset({"POST", "PUT", "PATCH"})  # DELETE is deliberately unsupported
ALLOWED_METHODS = WRITE_METHODS | {"GET"}

# Job names of the CI workflows, as GitHub reports them as status check contexts:
# `test (${{ matrix.python }})` rendered over the matrix ["3.12", "3.x"], plus every
# other job. scorecard is scheduled-only and never reports on a pull request, so it
# is not required. tests/test_repo_settings.py derives the set from the workflow
# files and fails when a job is added without being listed here. The container,
# node and notices jobs exist from WP0 on so the required set stays fixed in Wave 1.
REQUIRED_CHECKS: list[str] = [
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

BRANCH_RULESET_NAME = "main-protection"
TAG_RULESET_NAME = "release-tag-protection"
TAG_PATTERN = "refs/tags/v*"
# Built-in repository role ids: 1 read, 2 maintain, 4 write, 5 admin.
ADMIN_ROLE_ID = 5
# GitHub Actions app id: pinning it on every required check means no other status
# source with write access can satisfy a check.
GITHUB_ACTIONS_APP_ID = 15368

# Third-party actions the workflows may use (GitHub-owned `actions/*` and `github/*`
# are allowed through github_owned_allowed). tests/test_repo_settings.py fails when
# a workflow uses a third-party action that is not matched here: adding an action
# means adding it here on purpose. aquasecurity/setup-trivy is not used by a
# workflow directly: trivy-action runs it as a nested composite step.
# docker/setup-qemu-action is listed ahead of use for the multi-arch release (WP10).
ALLOWED_ACTION_PATTERNS: list[str] = [
    "anchore/sbom-action@*",
    "aquasecurity/setup-trivy@*",
    "aquasecurity/trivy-action@*",
    "docker/build-push-action@*",
    "docker/login-action@*",
    "docker/metadata-action@*",
    "docker/setup-buildx-action@*",
    "docker/setup-qemu-action@*",
    "gitleaks/gitleaks-action@*",
    "ossf/scorecard-action@*",
    "sigstore/cosign-installer@*",
]

_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_HTTP_STATUS_RE = re.compile(r"HTTP (\d{3})")

# Code scanning "default setup" must stay off: it rejects the SARIF uploads of the
# advanced CodeQL workflow, so the required `codeql` check would fail.
CODE_SCANNING_OFF = "not-configured"

Runner = Callable[..., Any]


class GhError(RuntimeError):
    """A gh invocation failed or returned something unusable."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------- the runner


def run_gh(method: str, endpoint: str, body: dict[str, Any] | None = None) -> Any:
    """Call `gh api` and return the parsed JSON, or None for an empty (204) response."""
    if method not in ALLOWED_METHODS:
        raise ValueError(f"unsupported HTTP method: {method}")
    cmd = [
        "gh", "api", "-X", method,
        "-H", "Accept: application/vnd.github+json",
        "-H", f"X-GitHub-Api-Version: {API_VERSION}",
        endpoint,
    ]  # fmt: skip
    payload = None
    if body is not None:
        cmd += ["--input", "-"]
        payload = json.dumps(body)
    try:
        proc = subprocess.run(
            cmd,
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            timeout=GH_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GhError(f"cannot run gh: {exc}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        match = _HTTP_STATUS_RE.search(detail)
        status = int(match.group(1)) if match else None
        raise GhError(f"{method} {endpoint} failed: {detail or 'no output'}", status=status)
    text = (proc.stdout or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise GhError(f"{method} {endpoint} returned invalid JSON") from exc


# ----------------------------------------------------------------- desired state


def _admin_pull_request_bypass() -> list[dict[str, Any]]:
    # Repository admin may bypass only through a pull request: a direct push to the
    # default branch is rejected even for the admin, while the owner can still merge
    # their own PR without a second reviewer.
    return [{"actor_id": ADMIN_ROLE_ID, "actor_type": "RepositoryRole", "bypass_mode": "pull_request"}]


def build_ruleset(checks: list[str]) -> list[dict[str, Any]]:
    """Return the two ruleset payloads: [default-branch ruleset, version-tag ruleset].

    Each dict is a valid body for POST /repos/{owner}/{repo}/rulesets and carries
    its own `target` ("branch" or "tag") and unique `name`.
    """
    if not checks:
        raise ValueError("at least one required status check is needed")
    branch = {
        "name": BRANCH_RULESET_NAME,
        "target": "branch",
        "enforcement": "active",
        "bypass_actors": _admin_pull_request_bypass(),
        "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
        "rules": [
            {
                "type": "pull_request",
                "parameters": {
                    "required_approving_review_count": 1,
                    "require_code_owner_review": True,
                    "dismiss_stale_reviews_on_push": True,
                    "required_review_thread_resolution": True,
                    "require_last_push_approval": False,
                    "allowed_merge_methods": ["squash"],
                },
            },
            {
                "type": "required_status_checks",
                "parameters": {
                    "strict_required_status_checks_policy": True,
                    "required_status_checks": [
                        {"context": check, "integration_id": GITHUB_ACTIONS_APP_ID} for check in checks
                    ],
                },
            },
            {"type": "non_fast_forward"},
            {"type": "deletion"},
            {"type": "required_linear_history"},
        ],
    }
    tags = {
        "name": TAG_RULESET_NAME,
        "target": "tag",
        "enforcement": "active",
        "bypass_actors": [],  # nobody may move, rewrite or delete a release tag
        "conditions": {"ref_name": {"include": [TAG_PATTERN], "exclude": []}},
        "rules": [{"type": "deletion"}, {"type": "update"}, {"type": "non_fast_forward"}],
    }
    return [branch, tags]


def build_repo_patch() -> dict[str, Any]:
    """Return the PATCH /repos/{owner}/{repo} body: squash-only merging and feature toggles.

    `has_discussions` is not in the documented PATCH schema, but the REST API
    accepts it (the gh CLI sends it); `check` reads it back, so a rejected
    value shows up as drift instead of passing silently.
    """
    return {
        "allow_squash_merge": True,
        "allow_merge_commit": False,
        "allow_rebase_merge": False,
        "delete_branch_on_merge": True,
        "has_issues": True,
        "has_wiki": False,
        "has_projects": False,
        "has_discussions": False,
    }


def build_security_patch() -> dict[str, Any]:
    """Return the PATCH /repos/{owner}/{repo} body for secret scanning and push protection."""
    return {
        "security_and_analysis": {
            "secret_scanning": {"status": "enabled"},
            "secret_scanning_push_protection": {"status": "enabled"},
        }
    }


def build_actions_settings() -> dict[str, dict[str, Any]]:
    """Return the Actions settings, one PUT body per endpoint.

    permissions -> PUT .../actions/permissions (only selected actions, SHA pinning required)
    selected_actions -> PUT .../actions/permissions/selected-actions (needs `permissions` first)
    workflow -> PUT .../actions/permissions/workflow
    fork_pr_contributor_approval -> PUT .../actions/permissions/fork-pr-contributor-approval
    """
    return {
        "permissions": {"enabled": True, "allowed_actions": "selected", "sha_pinning_required": True},
        "selected_actions": {
            "github_owned_allowed": True,
            "verified_allowed": False,
            "patterns_allowed": list(ALLOWED_ACTION_PATTERNS),
        },
        "workflow": {
            "default_workflow_permissions": "read",
            "can_approve_pull_request_reviews": False,
        },
        "fork_pr_contributor_approval": {"approval_policy": "all_external_contributors"},
    }


# Security features that are toggled by an argument-less PUT, and what GET reports.
_TOGGLE_ENDPOINTS = ("vulnerability-alerts", "automated-security-fixes", "private-vulnerability-reporting")


def _static_steps(repo: str) -> list[tuple[str, str, dict[str, Any] | None]]:
    """Return the fixed (method, endpoint, body) writes, in the order they are applied.

    The rulesets are not here: `apply` writes them before any of these.
    """
    base = f"repos/{repo}"
    actions = build_actions_settings()
    steps: list[tuple[str, str, dict[str, Any] | None]] = [
        ("PATCH", base, build_repo_patch()),
        ("PATCH", base, build_security_patch()),
        # Dependabot alerts must be on before security updates can be enabled.
        *(("PUT", f"{base}/{name}", None) for name in _TOGGLE_ENDPOINTS),
        # `permissions` must precede `selected-actions`, which needs allowed_actions=selected.
        ("PUT", f"{base}/actions/permissions", actions["permissions"]),
        ("PUT", f"{base}/actions/permissions/selected-actions", actions["selected_actions"]),
        ("PUT", f"{base}/actions/permissions/workflow", actions["workflow"]),
        (
            "PUT",
            f"{base}/actions/permissions/fork-pr-contributor-approval",
            actions["fork_pr_contributor_approval"],
        ),
    ]
    return steps


# ------------------------------------------------------------------------ apply


def _print_step(method: str, endpoint: str, body: dict[str, Any] | None) -> None:
    print(f"{method} {endpoint}")
    if body is not None:
        print(json.dumps(body, indent=2, sort_keys=True))


def _list_rulesets(repo: str, runner: Runner) -> list[dict[str, Any]]:
    listing = runner("GET", f"repos/{repo}/rulesets")
    if not isinstance(listing, list) or not all(isinstance(item, dict) for item in listing):
        raise GhError("unexpected response listing rulesets")
    return listing


def _upsert_ruleset(repo: str, ruleset: dict[str, Any], existing: list[dict[str, Any]], runner: Runner) -> None:
    match = next((r for r in existing if r.get("name") == ruleset["name"]), None)
    if match is None:
        runner("POST", f"repos/{repo}/rulesets", ruleset)
        return
    ruleset_id = match.get("id")
    if not isinstance(ruleset_id, int) or isinstance(ruleset_id, bool):
        raise GhError(f"ruleset {ruleset['name']!r} has no usable id")
    runner("PUT", f"repos/{repo}/rulesets/{ruleset_id}", ruleset)


def apply(repo: str, dry_run: bool, runner: Runner | None = None) -> None:
    """Apply the desired settings to `repo`; with dry_run only print the payloads."""
    rulesets = build_ruleset(REQUIRED_CHECKS)
    steps = _static_steps(repo)
    if dry_run:
        print(f"DRY RUN for {repo}: no GitHub calls are made.")
        for ruleset in rulesets:
            print(f"POST repos/{repo}/rulesets  (PUT .../rulesets/<id> instead if {ruleset['name']!r} exists)")
            print(json.dumps(ruleset, indent=2, sort_keys=True))
        for step in steps:
            _print_step(*step)
        print(
            f"check only (read-only, never written): GET repos/{repo}/code-scanning/default-setup "
            f"must report state {CODE_SCANNING_OFF!r}; code scanning default setup must stay off "
            "so the advanced CodeQL workflow can upload its results."
        )
        return
    runner = runner or run_gh
    # Read the ruleset list first so a malformed response aborts before anything changes,
    # then write both rulesets before every other setting: a later rejected call must
    # never leave the default branch unprotected.
    existing = _list_rulesets(repo, runner)
    for ruleset in rulesets:
        _upsert_ruleset(repo, ruleset, existing, runner)
        print(f"ok: ruleset {ruleset['name']}")
    for method, endpoint, body in steps:
        runner(method, endpoint, body)
        print(f"ok: {method} {endpoint}")


# ------------------------------------------------------------------------ check


def _describe(value: Any) -> str:
    return repr(value)


def _is_scalar(value: Any) -> bool:
    return isinstance(value, (str, int, float, bool)) or value is None


def _same_scalar(live: Any, desired: Any) -> bool:
    # bool is an int subclass: True must not equal 1.
    return type(live) is type(desired) and live == desired


def _diff_lists(live: Any, desired: list[Any], path: str) -> list[str]:
    if not isinstance(live, list):
        return [f"{path}: expected a list, found {_describe(live)}"]
    if all(_is_scalar(item) for item in desired) and all(_is_scalar(item) for item in live):
        missing = [item for item in desired if not any(_same_scalar(item, other) for other in live)]
        extra = [item for item in live if not any(_same_scalar(item, other) for other in desired)]
        return [f"{path}: missing {_describe(item)}" for item in missing] + [
            f"{path}: unexpected {_describe(item)}" for item in extra
        ]
    return [] if live == desired else [f"{path}: expected {_describe(desired)}, found {_describe(live)}"]


def _diff(live: Any, desired: Any, path: str) -> list[str]:
    where = path or "<root>"
    if isinstance(desired, dict):
        if not isinstance(live, dict):
            return [f"{where}: expected an object, found {_describe(live)}"]
        found: list[str] = []
        for key, wanted in desired.items():
            child = f"{path}.{key}" if path else str(key)
            if key not in live:
                found.append(f"{child}: missing (expected {_describe(wanted)})")
            else:
                found.extend(_diff(live[key], wanted, child))
        return found
    if isinstance(desired, list):
        return _diff_lists(live, desired, where)
    if _same_scalar(live, desired):
        return []
    return [f"{where}: expected {_describe(desired)}, found {_describe(live)}"]


def diff_settings(live: dict[str, Any], desired: dict[str, Any]) -> list[str]:
    """Return readable differences between live and desired settings; empty means identical.

    Every key in `desired` must be present in `live` with an equal value (extra
    live keys are ignored); lists of scalars compare as sets and report both
    missing and unexpected items; a bool never equals an int. A `live` value
    that is not an object is itself a difference, so bad data never reads as
    "no drift".
    """
    return _diff(live, desired, "")


def _expect_dict(value: Any, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"unexpected response for {what}: {_describe(value)[:80]}")
    return value


def _normalize_ruleset(ruleset: dict[str, Any]) -> dict[str, Any]:
    """Reshape a ruleset so order-insensitive parts compare cleanly."""
    rules = ruleset.get("rules")
    if not isinstance(rules, list) or not all(isinstance(r, dict) and "type" in r for r in rules):
        raise ValueError("ruleset has no usable rules list")
    by_type: dict[str, Any] = {}
    for rule in rules:
        params = copy.deepcopy(rule.get("parameters") or {})
        if rule["type"] == "required_status_checks":
            checks = params.pop("required_status_checks", None)
            if not isinstance(checks, list) or not all(isinstance(c, dict) and "context" in c for c in checks):
                raise ValueError("required_status_checks rule has no usable check list")
            params = {
                "strict_required_status_checks_policy": params.get("strict_required_status_checks_policy"),
                "checks": [f"{c['context']} (integration_id={c.get('integration_id')})" for c in checks],
            }
        by_type[rule["type"]] = params
    normalized: dict[str, Any] = {
        "name": ruleset.get("name"),
        "target": ruleset.get("target"),
        "enforcement": ruleset.get("enforcement"),
        "conditions": ruleset.get("conditions"),
        "rule_types": sorted(by_type),
        "rules": by_type,
    }
    actors = ruleset.get("bypass_actors")  # absent for tokens that cannot see it: stays a difference
    if isinstance(actors, list) and all(isinstance(a, dict) for a in actors):
        normalized["bypass_actors"] = sorted(
            f"{a.get('actor_type')}:{a.get('actor_id')}:{a.get('bypass_mode')}" for a in actors
        )
    return normalized


def _check_repo(repo: str, runner: Runner) -> list[str]:
    live = _expect_dict(runner("GET", f"repos/{repo}"), "repository")
    desired = {**build_repo_patch(), **build_security_patch()}
    return [f"repo: {d}" for d in diff_settings(live, desired)]


def _check_actions(repo: str, runner: Runner) -> list[str]:
    desired = build_actions_settings()
    base = f"repos/{repo}/actions/permissions"
    found: list[str] = []
    for key, endpoint in (
        ("permissions", base),
        ("selected_actions", f"{base}/selected-actions"),
        ("workflow", f"{base}/workflow"),
        ("fork_pr_contributor_approval", f"{base}/fork-pr-contributor-approval"),
    ):
        live = _expect_dict(runner("GET", endpoint), endpoint)
        found.extend(f"actions ({endpoint.rsplit('/', 1)[-1]}): {d}" for d in diff_settings(live, desired[key]))
    return found


def _check_code_scanning(repo: str, runner: Runner) -> list[str]:
    endpoint = f"repos/{repo}/code-scanning/default-setup"
    live = _expect_dict(runner("GET", endpoint), endpoint)
    state = live.get("state")
    if state == CODE_SCANNING_OFF:
        return []
    return [
        f"code scanning: default setup state is {_describe(state)}, expected {CODE_SCANNING_OFF!r} "
        "(it would reject the SARIF upload of the advanced CodeQL workflow)"
    ]


def _check_toggles(repo: str, runner: Runner) -> list[str]:
    base = f"repos/{repo}"
    found: list[str] = []
    # 204 means enabled, 404 means not enabled.
    try:
        runner("GET", f"{base}/vulnerability-alerts")
    except GhError as exc:
        if exc.status != 404:
            raise
        found.append("security: vulnerability-alerts (Dependabot alerts) are disabled")
    for name, desired in (
        ("private-vulnerability-reporting", {"enabled": True}),
        ("automated-security-fixes", {"enabled": True, "paused": False}),
    ):
        try:
            live = _expect_dict(runner("GET", f"{base}/{name}"), name)
        except GhError as exc:
            if exc.status != 404:
                raise
            found.append(f"security: {name} is not enabled")
            continue
        found.extend(f"security ({name}): {d}" for d in diff_settings(live, desired))
    return found


def _check_rulesets(repo: str, runner: Runner) -> list[str]:
    listing = _list_rulesets(repo, runner)
    found: list[str] = []
    for ruleset in build_ruleset(REQUIRED_CHECKS):
        name = ruleset["name"]
        match = next((r for r in listing if r.get("name") == name), None)
        if match is None:
            found.append(f"ruleset {name!r}: missing (not found on GitHub)")
            continue
        ruleset_id = match.get("id")
        if not isinstance(ruleset_id, int) or isinstance(ruleset_id, bool):
            raise ValueError(f"ruleset {name!r} has no usable id")
        live = _expect_dict(runner("GET", f"repos/{repo}/rulesets/{ruleset_id}"), f"ruleset {name}")
        diffs = diff_settings(_normalize_ruleset(live), _normalize_ruleset(ruleset))
        found.extend(f"ruleset {name!r}: {d}" for d in diffs)
    return found


def check(repo: str, runner: Runner | None = None) -> list[str]:
    """Compare live settings with the desired state using GET requests only.

    Returns the list of differences; empty means identical. Fails closed: any
    gh error or unexpected response shape becomes a non-empty result.
    """
    runner = runner or run_gh
    found: list[str] = []
    for label, section in (
        ("repo settings", _check_repo),
        ("actions settings", _check_actions),
        ("code scanning", _check_code_scanning),
        ("security features", _check_toggles),
        ("rulesets", _check_rulesets),
    ):
        try:
            found.extend(section(repo, runner))
        except (GhError, ValueError, TypeError, KeyError) as exc:
            found.append(f"{label}: cannot verify live state ({exc})")
    return found


# -------------------------------------------------------------------------- CLI


def _repo_arg(value: str) -> str:
    owner, _, name = value.partition("/")
    if not _REPO_RE.match(value) or owner in {".", ".."} or name in {".", ".."}:
        raise argparse.ArgumentTypeError(f"expected OWNER/REPO, got {value!r}")
    return value


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    apply_parser = sub.add_parser("apply", help="push the desired settings to the repository")
    apply_parser.add_argument("repo", type=_repo_arg)
    apply_parser.add_argument("--dry-run", action="store_true", help="print the payloads, make no gh calls")
    check_parser = sub.add_parser("check", help="report differences between live and desired settings")
    check_parser.add_argument("repo", type=_repo_arg)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "apply":
        try:
            apply(args.repo, args.dry_run)
        except GhError as exc:
            print(f"error: {exc}")
            return 1
        return 0
    differences = check(args.repo)
    for line in differences:
        print(line)
    if differences:
        print(f"{len(differences)} difference(s) from the desired settings.")
        return 1
    print("Live settings match the desired state.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
