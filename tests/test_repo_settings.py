"""Tests for scripts/apply_repo_settings.py (repo settings and rulesets as code).

No test touches GitHub: every GitHub call goes through the injectable runner,
which the tests replace with fakes.
"""

import copy
import fnmatch
import itertools
import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml

import apply_repo_settings as ars

WORKFLOWS_DIR = Path(__file__).resolve().parent.parent / ".github" / "workflows"
REPO = "404-dev-notFound/job-hunt-pipeline"
ADMIN_ROLE_ID = 5


# --------------------------------------------------------------------------- helpers


MATRIX_PLACEHOLDER = re.compile(r"\$\{\{ matrix\.([a-z_]+) \}\}")


# Triggers that make a workflow report check runs on a pull request.
PR_TRIGGERS = {"pull_request", "pull_request_target"}


def _triggers(workflow: dict) -> set[str]:
    """Trigger names of a parsed workflow (PyYAML parses the bare key `on` as True)."""
    raw = workflow.get(True, workflow.get("on"))
    if isinstance(raw, str):
        return {raw}
    if isinstance(raw, list):
        return set(raw)
    if isinstance(raw, dict):
        return set(raw)
    return set()


def _workflow_job_names(directory: Path = WORKFLOWS_DIR) -> list[tuple[str, bool, set[str]]]:
    """Return (filename, runs_on_pull_request, check names) for every workflow under `directory`.

    Check names are as GitHub reports them: a job without `name:` is reported under
    its job id. Shapes whose check name would have to be guessed (reusable-workflow
    calls, matrix `include`/`exclude` or computed matrices, matrix keys missing from
    the name, other `${{ }}` expressions in a name) fail loudly instead, so a new job can never slip past
    the required-checks test.
    """
    found: list[tuple[str, bool, set[str]]] = []
    for path in sorted([*directory.glob("*.yml"), *directory.glob("*.yaml")]):
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        names: set[str] = set()
        for job_id, job in (workflow.get("jobs") or {}).items():
            where = f"{path.name} job {job_id!r}"
            assert "uses" not in job, f"{where} is a reusable-workflow call; its check names cannot be derived"
            matrix = (job.get("strategy") or {}).get("matrix") or {}
            plain = isinstance(matrix, dict) and all(isinstance(values, list) for values in matrix.values())
            assert plain and not {"include", "exclude"} & set(matrix), f"{where} has an unsupported matrix"
            name = job.get("name") or job_id
            used = MATRIX_PLACEHOLDER.findall(name)
            assert name.count("${{") == len(used) and set(used) <= set(matrix), (
                f"{where} has an unsupported name expression: {name!r}"
            )
            assert set(used) == set(matrix), f"{where} has a matrix key its name does not use; check names are ambiguous"
            for values in itertools.product(*matrix.values()):
                row = dict(zip(matrix, values, strict=True))
                names.add(MATRIX_PLACEHOLDER.sub(lambda match, row=row: str(row[match[1]]), name))
        found.append((path.name, bool(_triggers(workflow) & PR_TRIGGERS), names))
    return found


def _rendered_job_names(directory: Path = WORKFLOWS_DIR) -> set[str]:
    """Check names of every job in every workflow under `directory`."""
    return {name for _, _, names in _workflow_job_names(directory) for name in names}


def _pr_job_names(directory: Path = WORKFLOWS_DIR) -> set[str]:
    """Check names of jobs whose workflow triggers on a pull request."""
    return {name for _, on_pr, names in _workflow_job_names(directory) if on_pr for name in names}


def _unrequired_jobs(directory: Path = WORKFLOWS_DIR) -> set[str]:
    """Jobs that report on pull requests but are not required checks.

    A job is exempt if and only if its workflow has no pull_request trigger (a
    schedule, manual or tag-push workflow can never report on a PR).
    """
    return _pr_job_names(directory) - set(ars.REQUIRED_CHECKS)


def _write_workflow(directory: Path, filename: str, jobs: dict, triggers=("pull_request",)) -> None:
    on = triggers if isinstance(triggers, (str, dict)) else list(triggers)
    document = {"name": filename, True: on, "jobs": jobs}
    (directory / filename).write_text(yaml.safe_dump(document), encoding="utf-8")


def _rulesets() -> dict[str, dict]:
    return {r["target"]: r for r in ars.build_ruleset(ars.REQUIRED_CHECKS)}


def _branch() -> dict:
    return _rulesets()["branch"]


def _tag() -> dict:
    return _rulesets()["tag"]


def _rule(ruleset: dict, rule_type: str) -> dict | None:
    matches = [r for r in ruleset["rules"] if r["type"] == rule_type]
    assert len(matches) <= 1, f"duplicate {rule_type} rule"
    return matches[0] if matches else None


class FakeGitHub:
    """In-memory stand-in for the runner: serves GETs from desired state, records calls."""

    def __init__(self, repo: str = REPO) -> None:
        self.repo = repo
        self.calls: list[tuple[str, str, dict | None]] = []
        self.errors: dict[str, Exception] = {}
        self.overrides: dict[str, object] = {}
        self.state = self._desired_state()

    def _desired_state(self) -> dict[str, object]:
        base = f"repos/{self.repo}"
        patch = ars.build_repo_patch()
        security = ars.build_security_patch()
        actions = ars.build_actions_settings()
        repo_json = {
            **patch,
            "id": 1,
            "full_name": self.repo,
            "visibility": "public",
            "security_and_analysis": {
                **security["security_and_analysis"],
                "advanced_security": {"status": "enabled"},
            },
        }
        state: dict[str, object] = {
            base: repo_json,
            f"{base}/actions/permissions": {**actions["permissions"], "selected_actions_url": "https://x/y"},
            f"{base}/actions/permissions/selected-actions": copy.deepcopy(actions["selected_actions"]),
            f"{base}/code-scanning/default-setup": {"state": "not-configured", "languages": []},
            f"{base}/actions/permissions/workflow": dict(actions["workflow"]),
            f"{base}/actions/permissions/fork-pr-contributor-approval": dict(
                actions["fork_pr_contributor_approval"]
            ),
            f"{base}/private-vulnerability-reporting": {"enabled": True},
            f"{base}/automated-security-fixes": {"enabled": True, "paused": False},
            f"{base}/vulnerability-alerts": None,  # 204 No Content means enabled
        }
        listing = []
        for number, ruleset in enumerate(ars.build_ruleset(ars.REQUIRED_CHECKS), start=100):
            live = copy.deepcopy(ruleset)
            live["id"] = number
            live["source_type"] = "Repository"
            live["current_user_can_bypass"] = "always"
            for rule in live["rules"]:
                if rule["type"] == "required_status_checks":
                    for check in rule["parameters"]["required_status_checks"]:
                        check["integration_id"] = 15368
            state[f"{base}/rulesets/{number}"] = live
            listing.append({"id": number, "name": ruleset["name"], "target": ruleset["target"]})
        state[f"{base}/rulesets"] = listing
        return state

    def __call__(self, method: str, endpoint: str, body: dict | None = None):
        self.calls.append((method, endpoint, body))
        if endpoint in self.errors:
            raise self.errors[endpoint]
        if method != "GET":
            return None
        if endpoint in self.overrides:
            return self.overrides[endpoint]
        if endpoint not in self.state:
            raise ars.GhError(f"unexpected GET {endpoint}", status=404)
        return copy.deepcopy(self.state[endpoint])

    def set(self, endpoint_suffix: str, value: object) -> None:
        self.overrides[f"repos/{self.repo}{endpoint_suffix}"] = value


# --------------------------------------------------------------- ruleset: branch rules


def test_ruleset_requires_pr_one_code_owner_review_and_dismisses_stale():
    params = _rule(_branch(), "pull_request")["parameters"]
    assert params["required_approving_review_count"] == 1
    assert params["require_code_owner_review"] is True
    assert params["dismiss_stale_reviews_on_push"] is True
    assert params["required_review_thread_resolution"] is True


def test_ruleset_blocks_force_push_and_deletion_and_requires_linear_history():
    branch = _branch()
    for rule_type in ("non_fast_forward", "deletion", "required_linear_history"):
        assert _rule(branch, rule_type) is not None, f"missing {rule_type}"


def test_branch_ruleset_targets_default_branch_and_is_active():
    branch = _branch()
    assert branch["enforcement"] == "active"
    assert branch["conditions"] == {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}}


def test_ruleset_bypass_is_repo_admin_only():
    assert _branch()["bypass_actors"] == [
        {"actor_id": ADMIN_ROLE_ID, "actor_type": "RepositoryRole", "bypass_mode": "pull_request"}
    ]


def test_ruleset_bypass_mode_never_allows_direct_push():
    # "always" would let the admin push straight to main; "exempt" skips audit entries.
    for ruleset in ars.build_ruleset(ars.REQUIRED_CHECKS):
        for actor in ruleset["bypass_actors"]:
            assert actor["bypass_mode"] == "pull_request"


def test_branch_ruleset_has_no_update_rule_that_would_block_pr_merges():
    assert _rule(_branch(), "update") is None


def test_required_status_checks_rule_is_strict_with_every_check():
    params = _rule(_branch(), "required_status_checks")["parameters"]
    assert params["strict_required_status_checks_policy"] is True
    contexts = [c["context"] for c in params["required_status_checks"]]
    assert contexts == ars.REQUIRED_CHECKS
    assert len(set(contexts)) == len(contexts)


def test_required_checks_are_pinned_to_the_github_actions_app():
    # Without integration_id any status source with write access could satisfy a check.
    params = _rule(_branch(), "required_status_checks")["parameters"]
    assert ars.GITHUB_ACTIONS_APP_ID == 15368
    assert all(c["integration_id"] == 15368 for c in params["required_status_checks"])


def test_build_ruleset_uses_the_checks_it_is_given():
    rulesets = {r["target"]: r for r in ars.build_ruleset(["only-one"])}
    params = _rule(rulesets["branch"], "required_status_checks")["parameters"]
    assert [c["context"] for c in params["required_status_checks"]] == ["only-one"]


def test_build_ruleset_rejects_empty_checks():
    # An empty list would silently create a ruleset that requires nothing.
    with pytest.raises(ValueError):
        ars.build_ruleset([])


def test_build_ruleset_is_pure():
    first = ars.build_ruleset(ars.REQUIRED_CHECKS)
    first[0]["rules"].clear()
    assert ars.build_ruleset(ars.REQUIRED_CHECKS)[0]["rules"]


# ---------------------------------------------------------------- ruleset: tag rules


def test_tag_ruleset_blocks_deletion_update_and_force_push_of_version_tags():
    tag = _tag()
    assert tag["enforcement"] == "active"
    assert tag["conditions"] == {"ref_name": {"include": ["refs/tags/v*"], "exclude": []}}
    for rule_type in ("deletion", "update", "non_fast_forward"):
        assert _rule(tag, rule_type) is not None, f"missing {rule_type}"
    assert tag["bypass_actors"] == []


def test_rulesets_have_distinct_names():
    names = [r["name"] for r in ars.build_ruleset(ars.REQUIRED_CHECKS)]
    assert len(names) == len(set(names)) == 2


# ------------------------------------------------------------------- required checks


# Jobs that run on every pull request but are deliberately not required (owner's decision).
OPTIONAL_CHECKS = {"contrib-linkedin-guest", "contrib-claude-bridge"}


def _required_check_problems(directory: Path, required: list[str], optional: frozenset | set = frozenset()) -> list[str]:
    """Everything wrong between `required` and the workflows under `directory`."""
    problems: list[str] = []
    missing = set(required) - _rendered_job_names(directory)
    if missing:
        problems.append(f"required but no such job: {sorted(missing)}")
    # A required check from a workflow that never runs on a PR would block every merge.
    never_on_pr = (set(required) - _pr_job_names(directory)) - missing
    if never_on_pr:
        problems.append(f"required checks from non-PR workflows: {sorted(never_on_pr)}")
    # Adding a PR-triggered job without requiring it must fail here.
    unrequired = _pr_job_names(directory) - set(required) - set(optional)
    if unrequired:
        problems.append(f"CI jobs that are not required checks: {sorted(unrequired)}")
    if len(required) != len(set(required)):
        problems.append("duplicate entries in required checks")
    return problems


def test_required_checks_match_workflow_job_names():
    assert _required_check_problems(WORKFLOWS_DIR, ars.REQUIRED_CHECKS, OPTIONAL_CHECKS) == []


def test_the_contrib_checks_run_on_pull_requests_and_are_not_required():
    assert _unrequired_jobs() == OPTIONAL_CHECKS


def test_real_non_pr_workflows_are_exempt_automatically():
    by_file = {name: (on_pr, jobs) for name, on_pr, jobs in _workflow_job_names()}
    for filename in ("scorecard.yml", "release.yml", "e2e.yml"):
        on_pr, jobs = by_file[filename]
        assert on_pr is False, f"{filename} unexpectedly triggers on pull requests"
        assert jobs and jobs.isdisjoint(ars.REQUIRED_CHECKS)
        assert jobs.isdisjoint(_unrequired_jobs())


def test_pr_triggered_job_that_is_not_required_is_reported(tmp_path):
    _write_workflow(tmp_path, "scan.yml", {"scan": {"name": "scan", "runs-on": "x", "steps": []}})
    assert _unrequired_jobs(tmp_path) == {"scan"}


@pytest.mark.parametrize(
    "triggers",
    [
        {"schedule": [{"cron": "0 0 * * 1"}], "workflow_dispatch": None},
        {"push": {"tags": ["v*"]}},
        "workflow_dispatch",
        ["push", "schedule"],
    ],
)
def test_job_in_workflow_without_pull_request_trigger_is_exempt(tmp_path, triggers):
    _write_workflow(tmp_path, "nightly.yml", {"nightly": {"runs-on": "x", "steps": []}}, triggers=triggers)
    assert _rendered_job_names(tmp_path) == {"nightly"}
    assert _unrequired_jobs(tmp_path) == set()


@pytest.mark.parametrize(
    "triggers",
    [
        "pull_request",
        ["push", "pull_request"],
        {"push": {"tags": ["v*"]}, "pull_request": None},
        {"pull_request_target": None},
    ],
)
def test_adding_a_pull_request_trigger_ends_the_exemption(tmp_path, triggers):
    # A PR-triggered job cannot hide in a file that used to be exempt.
    jobs = {"nightly": {"runs-on": "x", "steps": []}}
    _write_workflow(tmp_path, "nightly.yml", jobs, triggers={"schedule": [{"cron": "0 0 * * 1"}]})
    assert _unrequired_jobs(tmp_path) == set()
    _write_workflow(tmp_path, "nightly.yml", jobs, triggers=triggers)
    assert _unrequired_jobs(tmp_path) == {"nightly"}


def test_exemption_is_per_workflow_not_per_job_name(tmp_path):
    _write_workflow(tmp_path, "a.yml", {"scorecard": {"runs-on": "x"}}, triggers="schedule")
    _write_workflow(tmp_path, "b.yml", {"other": {"runs-on": "x"}}, triggers="pull_request")
    assert _unrequired_jobs(tmp_path) == {"other"}


def test_required_check_that_only_exists_in_a_non_pr_workflow_is_a_failure(tmp_path):
    _write_workflow(tmp_path, "pr.yml", {"lint": {"runs-on": "x"}})
    _write_workflow(tmp_path, "tag.yml", {"publish": {"runs-on": "x"}}, triggers={"push": {"tags": ["v*"]}})
    assert _required_check_problems(tmp_path, ["lint"]) == []
    problems = _required_check_problems(tmp_path, ["lint", "publish"])
    assert len(problems) == 1 and "non-PR" in problems[0] and "publish" in problems[0]


def test_required_check_with_no_such_job_and_unrequired_pr_job_are_failures(tmp_path):
    _write_workflow(tmp_path, "pr.yml", {"lint": {"runs-on": "x"}, "extra": {"runs-on": "x"}})
    problems = " | ".join(_required_check_problems(tmp_path, ["lint", "ghost"]))
    assert "no such job" in problems and "ghost" in problems
    assert "not required" in problems and "extra" in problems


def test_nameless_extra_job_is_reported_under_its_job_id_as_unrequired(tmp_path):
    _write_workflow(tmp_path, "new-scanner.yml", {"new-scanner": {"runs-on": "ubuntu-latest", "steps": []}})
    assert _rendered_job_names(tmp_path) == {"new-scanner"}
    assert _unrequired_jobs(tmp_path) == {"new-scanner"}


def test_nameless_job_whose_id_is_a_required_check_counts_as_required(tmp_path):
    _write_workflow(tmp_path, "lint.yml", {"lint": {"runs-on": "ubuntu-latest", "steps": []}})
    assert _unrequired_jobs(tmp_path) == set()


def test_named_job_is_reported_under_its_name_not_its_id(tmp_path):
    _write_workflow(tmp_path, "w.yml", {"job1": {"name": "lint", "runs-on": "x", "steps": []}})
    assert _rendered_job_names(tmp_path) == {"lint"}


def test_python_matrix_name_is_expanded(tmp_path):
    job = {
        "name": "test (${{ matrix.python }})",
        "strategy": {"matrix": {"python": ["3.12", "3.x"]}},
        "runs-on": "x",
        "steps": [],
    }
    _write_workflow(tmp_path, "t.yml", {"t": job})
    assert _rendered_job_names(tmp_path) == {"test (3.12)", "test (3.x)"}


def test_two_matrix_keys_expand_to_every_combination(tmp_path):
    job = {
        "name": "build (${{ matrix.image }}, ${{ matrix.arch }})",
        "strategy": {"matrix": {"image": ["a", "b"], "arch": ["x", "y"]}},
        "runs-on": "x",
    }
    _write_workflow(tmp_path, "b.yml", {"b": job})
    assert _rendered_job_names(tmp_path) == {"build (a, x)", "build (a, y)", "build (b, x)", "build (b, y)"}


@pytest.mark.parametrize(
    "job, message",
    [
        (
            {"name": "t (${{ matrix.os }})", "strategy": {"matrix": {"os": "${{ fromJSON(x) }}"}}, "runs-on": "x"},
            "unsupported matrix",
        ),
        ({"name": "t (${{ matrix.os }})", "strategy": {"matrix": {"python": ["3"]}}}, "unsupported name expression"),
        (
            {"name": "t (${{ matrix.os }})", "strategy": {"matrix": {"python": ["3.12"], "os": ["a"]}}, "runs-on": "x"},
            "ambiguous",
        ),
        (
            {"name": "t (${{ matrix.python }})", "strategy": {"matrix": {"python": ["3.12"], "include": []}}},
            "unsupported matrix",
        ),
        ({"uses": "./.github/workflows/reusable.yml"}, "reusable-workflow"),
        ({"name": "t (${{ github.event_name }})", "runs-on": "x"}, "unsupported name expression"),
        ({"strategy": {"matrix": {"python": ["3.12"]}}, "runs-on": "x"}, "ambiguous"),
    ],
)
def test_unguessable_job_shapes_fail_loudly(tmp_path, job, message):
    _write_workflow(tmp_path, "odd.yml", {"odd": job})
    with pytest.raises(AssertionError, match=message):
        _rendered_job_names(tmp_path)


def test_yaml_extension_workflows_are_scanned(tmp_path):
    _write_workflow(tmp_path, "extra.yaml", {"extra": {"runs-on": "x", "steps": []}})
    assert _unrequired_jobs(tmp_path) == {"extra"}


# ------------------------------------------------------------------- repo + actions


def test_repo_patch_is_squash_only():
    patch = ars.build_repo_patch()
    assert patch["allow_squash_merge"] is True
    assert patch["allow_merge_commit"] is False
    assert patch["allow_rebase_merge"] is False
    assert patch["delete_branch_on_merge"] is True


def test_repo_patch_disables_wiki_projects_discussions_and_keeps_issues():
    patch = ars.build_repo_patch()
    assert patch["has_wiki"] is False
    assert patch["has_projects"] is False
    assert patch["has_discussions"] is False
    assert patch["has_issues"] is True


def test_security_patch_enables_secret_scanning_and_push_protection():
    assert ars.build_security_patch() == {
        "security_and_analysis": {
            "secret_scanning": {"status": "enabled"},
            "secret_scanning_push_protection": {"status": "enabled"},
        }
    }


def test_actions_settings_are_read_only_token():
    actions = ars.build_actions_settings()
    assert actions["workflow"] == {
        "default_workflow_permissions": "read",
        "can_approve_pull_request_reviews": False,
    }


def test_actions_settings_require_approval_for_all_outside_contributors():
    actions = ars.build_actions_settings()
    assert actions["fork_pr_contributor_approval"] == {"approval_policy": "all_external_contributors"}


def test_actions_permissions_allow_only_selected_actions_pinned_to_shas():
    assert ars.build_actions_settings()["permissions"] == {
        "enabled": True,
        "allowed_actions": "selected",
        "sha_pinning_required": True,
    }


def test_selected_actions_allow_github_owned_and_listed_third_party_only():
    selected = ars.build_actions_settings()["selected_actions"]
    assert selected["github_owned_allowed"] is True
    assert selected["verified_allowed"] is False
    patterns = selected["patterns_allowed"]
    assert patterns and len(set(patterns)) == len(patterns)
    for pattern in patterns:
        # exact owner/repo, any ref: no owner-wide or catch-all wildcards
        assert re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+@\*", pattern), pattern


GITHUB_OWNED_OWNERS = {"actions", "github"}


def _third_party_uses(directory: Path = WORKFLOWS_DIR) -> set[str]:
    found: set[str] = set()
    for path in sorted(directory.glob("*.y*ml")):
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        for job in (workflow.get("jobs") or {}).values():
            refs = [job["uses"]] if "uses" in job else []
            refs += [step["uses"] for step in job.get("steps") or [] if "uses" in step]
            for ref in refs:
                if ref.startswith(("./", "docker://")):
                    continue
                if ref.split("/", 1)[0] not in GITHUB_OWNED_OWNERS:
                    found.add(ref)
    return found


def _unlisted_actions(uses: set[str], patterns: list[str]) -> list[str]:
    return sorted(u for u in uses if not any(fnmatch.fnmatchcase(u, p) for p in patterns))


def test_every_third_party_action_in_the_workflows_is_allow_listed():
    # Intended governance: a workflow that starts using a new third-party action
    # fails here until it is added to ALLOWED_ACTION_PATTERNS on purpose.
    uses = _third_party_uses()
    assert uses, "expected the workflows to use third-party actions"
    patterns = ars.build_actions_settings()["selected_actions"]["patterns_allowed"]
    assert _unlisted_actions(uses, patterns) == []


def test_unlisted_third_party_action_is_reported(tmp_path):
    sha = "0123456789012345678901234567890123456789"
    workflow = {
        "on": "push",
        "jobs": {"j": {"runs-on": "x", "steps": [{"uses": f"evil/thing@{sha}"}, {"uses": f"actions/checkout@{sha}"}]}},
    }
    (tmp_path / "w.yml").write_text(yaml.safe_dump(workflow), encoding="utf-8")
    uses = _third_party_uses(tmp_path)
    assert uses == {f"evil/thing@{sha}"}
    patterns = ars.build_actions_settings()["selected_actions"]["patterns_allowed"]
    assert _unlisted_actions(uses, patterns) == sorted(uses)


def test_builders_return_fresh_objects():
    ars.build_repo_patch()["has_wiki"] = True
    ars.build_actions_settings()["workflow"]["default_workflow_permissions"] = "write"
    assert ars.build_repo_patch()["has_wiki"] is False
    assert ars.build_actions_settings()["workflow"]["default_workflow_permissions"] == "read"


# ------------------------------------------------------------------- apply / dry run


def _boom(*args, **kwargs):
    raise AssertionError(f"gh was called during a dry run: {args}")


def test_dry_run_makes_no_gh_calls(monkeypatch, capsys):
    monkeypatch.setattr(ars, "run_gh", _boom)
    monkeypatch.setattr(subprocess, "run", _boom)
    ars.apply(REPO, dry_run=True)
    out = capsys.readouterr().out
    assert "dry run" in out.lower()
    assert "~DEFAULT_BRANCH" in out and "refs/tags/v*" in out
    assert "all_external_contributors" in out
    assert "allow_merge_commit" in out
    assert "actions/permissions/selected-actions" in out
    assert "sha_pinning_required" in out
    assert "code-scanning/default-setup" in out and "not-configured" in out


def test_dry_run_cli_exits_zero_without_calling_gh(monkeypatch):
    monkeypatch.setattr(ars, "run_gh", _boom)
    monkeypatch.setattr(subprocess, "run", _boom)
    assert ars.main(["apply", REPO, "--dry-run"]) == 0


def test_apply_creates_rulesets_and_sets_every_setting():
    gh = FakeGitHub()
    gh.set("/rulesets", [])
    ars.apply(REPO, dry_run=False, runner=gh)
    base = f"repos/{REPO}"
    by_call = {(m, e): b for m, e, b in gh.calls}
    patches = [b for m, e, b in gh.calls if (m, e) == ("PATCH", base)]
    assert ars.build_repo_patch() in patches
    assert ars.build_security_patch() in patches
    assert by_call[("PUT", f"{base}/actions/permissions/workflow")] == ars.build_actions_settings()["workflow"]
    assert by_call[("PUT", f"{base}/actions/permissions/fork-pr-contributor-approval")] == {
        "approval_policy": "all_external_contributors"
    }
    for endpoint in ("private-vulnerability-reporting", "vulnerability-alerts", "automated-security-fixes"):
        assert ("PUT", f"{base}/{endpoint}") in by_call
    posted = [b for m, e, b in gh.calls if (m, e) == ("POST", f"{base}/rulesets")]
    assert posted == ars.build_ruleset(ars.REQUIRED_CHECKS)


def test_apply_updates_existing_rulesets_by_name_instead_of_duplicating():
    gh = FakeGitHub()
    wanted = ars.build_ruleset(ars.REQUIRED_CHECKS)
    gh.set(
        "/rulesets",
        [{"id": 7, "name": wanted[0]["name"], "target": wanted[0]["target"]}],
    )
    ars.apply(REPO, dry_run=False, runner=gh)
    methods = {(m, e) for m, e, _ in gh.calls}
    assert ("PUT", f"repos/{REPO}/rulesets/7") in methods
    posts = [b for m, e, b in gh.calls if m == "POST"]
    assert [p["name"] for p in posts] == [wanted[1]["name"]]


def _write_calls(gh: FakeGitHub) -> list[tuple[str, str, dict | None]]:
    return [c for c in gh.calls if c[0] in ars.WRITE_METHODS]


def test_apply_writes_rulesets_before_any_other_setting():
    # A rejected later call must never leave main unprotected.
    gh = FakeGitHub()
    gh.set("/rulesets", [])
    ars.apply(REPO, dry_run=False, runner=gh)
    writes = _write_calls(gh)
    assert [(m, e) for m, e, _ in writes[:2]] == [("POST", f"repos/{REPO}/rulesets")] * 2
    assert all("rulesets" not in e for _, e, _ in writes[2:])
    assert gh.calls[0][:2] == ("GET", f"repos/{REPO}/rulesets")


def test_apply_updates_existing_rulesets_first_too():
    gh = FakeGitHub()
    wanted = ars.build_ruleset(ars.REQUIRED_CHECKS)
    gh.set("/rulesets", [{"id": i, "name": r["name"], "target": r["target"]} for i, r in enumerate(wanted, 7)])
    ars.apply(REPO, dry_run=False, runner=gh)
    first_two = [(m, e) for m, e, _ in _write_calls(gh)[:2]]
    assert first_two == [("PUT", f"repos/{REPO}/rulesets/7"), ("PUT", f"repos/{REPO}/rulesets/8")]


@pytest.mark.parametrize(
    "failing",
    [
        "",
        "/actions/permissions",
        "/actions/permissions/selected-actions",
        "/actions/permissions/workflow",
        "/private-vulnerability-reporting",
    ],
)
def test_a_later_failure_still_leaves_the_rulesets_applied(failing):
    gh = FakeGitHub()
    gh.set("/rulesets", [])
    gh.errors[f"repos/{REPO}{failing}"] = ars.GhError("rejected", status=403)
    with pytest.raises(ars.GhError):
        ars.apply(REPO, dry_run=False, runner=gh)
    posted = [b["name"] for m, e, b in gh.calls if (m, e) == ("POST", f"repos/{REPO}/rulesets")]
    assert posted == [r["name"] for r in ars.build_ruleset(ars.REQUIRED_CHECKS)]


def test_apply_sets_actions_permissions_before_the_selected_actions_list():
    gh = FakeGitHub()
    gh.set("/rulesets", [])
    ars.apply(REPO, dry_run=False, runner=gh)
    base = f"repos/{REPO}/actions/permissions"
    actions = ars.build_actions_settings()
    puts = [(e, b) for m, e, b in gh.calls if m == "PUT"]
    endpoints = [e for e, _ in puts]
    assert endpoints.index(base) < endpoints.index(f"{base}/selected-actions")
    assert dict(puts)[base] == actions["permissions"]
    assert dict(puts)[f"{base}/selected-actions"] == actions["selected_actions"]


def test_apply_never_deletes():
    gh = FakeGitHub()
    gh.set("/rulesets", [])
    ars.apply(REPO, dry_run=False, runner=gh)
    assert all(m != "DELETE" for m, _, _ in gh.calls)


def test_apply_enables_dependabot_alerts_before_security_updates():
    gh = FakeGitHub()
    gh.set("/rulesets", [])
    ars.apply(REPO, dry_run=False, runner=gh)
    puts = [e.rsplit("/", 1)[-1] for m, e, _ in gh.calls if m == "PUT"]
    assert puts.index("vulnerability-alerts") < puts.index("automated-security-fixes")


def test_apply_propagates_gh_errors():
    gh = FakeGitHub()
    gh.set("/rulesets", [])
    gh.errors[f"repos/{REPO}/actions/permissions/workflow"] = ars.GhError("boom", status=403)
    with pytest.raises(ars.GhError):
        ars.apply(REPO, dry_run=False, runner=gh)


def test_apply_with_malformed_ruleset_listing_fails_closed():
    gh = FakeGitHub()
    gh.set("/rulesets", {"message": "not a list"})
    with pytest.raises(ars.GhError):
        ars.apply(REPO, dry_run=False, runner=gh)
    assert not [c for c in gh.calls if c[0] in ("POST",)]


# ------------------------------------------------------------------------ check


def test_check_returns_empty_list_when_live_matches():
    gh = FakeGitHub()
    assert ars.check(REPO, runner=gh) == []


def test_check_only_uses_read_requests():
    gh = FakeGitHub()
    ars.check(REPO, runner=gh)
    assert gh.calls and {m for m, _, _ in gh.calls} == {"GET"}


def _mutate_ruleset(gh: FakeGitHub, target: str, mutate) -> None:
    for value in gh.state.values():
        if isinstance(value, dict) and value.get("target") == target and "rules" in value:
            mutate(value)


def _drop_rule(rule_type: str):
    def mutate(ruleset: dict) -> None:
        ruleset["rules"] = [r for r in ruleset["rules"] if r["type"] != rule_type]

    return mutate


@pytest.mark.parametrize("rule_type", ["non_fast_forward", "deletion", "required_linear_history", "pull_request"])
def test_check_flags_missing_branch_rule(rule_type):
    gh = FakeGitHub()
    _mutate_ruleset(gh, "branch", _drop_rule(rule_type))
    diffs = ars.check(REPO, runner=gh)
    assert diffs and any(rule_type in d for d in diffs)


@pytest.mark.parametrize("rule_type", ["deletion", "update", "non_fast_forward"])
def test_check_flags_missing_tag_rule(rule_type):
    gh = FakeGitHub()
    _mutate_ruleset(gh, "tag", _drop_rule(rule_type))
    assert any(rule_type in d for d in ars.check(REPO, runner=gh))


def test_check_flags_weakened_pull_request_parameters():
    gh = FakeGitHub()

    def weaken(ruleset: dict) -> None:
        params = _rule(ruleset, "pull_request")["parameters"]
        params["required_approving_review_count"] = 0
        params["require_code_owner_review"] = False
        params["dismiss_stale_reviews_on_push"] = False

    _mutate_ruleset(gh, "branch", weaken)
    diffs = "\n".join(ars.check(REPO, runner=gh))
    for field in ("required_approving_review_count", "require_code_owner_review", "dismiss_stale_reviews_on_push"):
        assert field in diffs


def test_check_flags_missing_required_status_check_and_loose_policy():
    gh = FakeGitHub()

    def weaken(ruleset: dict) -> None:
        params = _rule(ruleset, "required_status_checks")["parameters"]
        params["required_status_checks"] = params["required_status_checks"][1:]
        params["strict_required_status_checks_policy"] = False

    _mutate_ruleset(gh, "branch", weaken)
    diffs = "\n".join(ars.check(REPO, runner=gh))
    assert ars.REQUIRED_CHECKS[0] in diffs
    assert "strict_required_status_checks_policy" in diffs


def test_check_flags_broader_bypass_and_inactive_enforcement():
    gh = FakeGitHub()

    def weaken(ruleset: dict) -> None:
        ruleset["bypass_actors"][0]["bypass_mode"] = "always"
        ruleset["enforcement"] = "evaluate"

    _mutate_ruleset(gh, "branch", weaken)
    diffs = "\n".join(ars.check(REPO, runner=gh))
    assert "bypass" in diffs and "enforcement" in diffs


def test_check_flags_ruleset_without_visible_bypass_actors():
    # Non-admin tokens do not see bypass_actors; that must not read as "no drift".
    gh = FakeGitHub()
    _mutate_ruleset(gh, "branch", lambda r: r.pop("bypass_actors"))
    assert ars.check(REPO, runner=gh)


def test_check_flags_missing_ruleset():
    gh = FakeGitHub()
    gh.set("/rulesets", [])
    diffs = ars.check(REPO, runner=gh)
    assert any("ruleset" in d and "missing" in d for d in diffs)


def test_check_flags_repo_settings_drift():
    gh = FakeGitHub()
    live = gh.state[f"repos/{REPO}"]
    live["allow_merge_commit"] = True
    live["has_wiki"] = True
    live["has_discussions"] = True
    live["security_and_analysis"]["secret_scanning_push_protection"] = {"status": "disabled"}
    diffs = "\n".join(ars.check(REPO, runner=gh))
    for field in ("allow_merge_commit", "has_wiki", "has_discussions", "secret_scanning_push_protection"):
        assert field in diffs


def test_check_flags_actions_drift():
    gh = FakeGitHub()
    gh.state[f"repos/{REPO}/actions/permissions/workflow"] = {
        "default_workflow_permissions": "write",
        "can_approve_pull_request_reviews": True,
    }
    gh.state[f"repos/{REPO}/actions/permissions/fork-pr-contributor-approval"] = {
        "approval_policy": "first_time_contributors"
    }
    diffs = "\n".join(ars.check(REPO, runner=gh))
    for field in ("default_workflow_permissions", "can_approve_pull_request_reviews", "approval_policy"):
        assert field in diffs


def test_check_flags_required_check_from_any_source():
    gh = FakeGitHub()

    def loosen(ruleset: dict) -> None:
        checks = _rule(ruleset, "required_status_checks")["parameters"]["required_status_checks"]
        checks[0].pop("integration_id")
        checks[1]["integration_id"] = 999

    _mutate_ruleset(gh, "branch", loosen)
    diffs = " | ".join(ars.check(REPO, runner=gh))
    assert "integration_id" in diffs
    assert ars.REQUIRED_CHECKS[0] in diffs and ars.REQUIRED_CHECKS[1] in diffs


def test_check_flags_actions_allow_list_drift():
    gh = FakeGitHub()
    base = f"repos/{REPO}/actions/permissions"
    gh.state[base] = {"enabled": True, "allowed_actions": "all", "sha_pinning_required": False}
    gh.state[f"{base}/selected-actions"] = {
        "github_owned_allowed": True,
        "verified_allowed": True,
        "patterns_allowed": ["evil/thing@*"],
    }
    diffs = " | ".join(ars.check(REPO, runner=gh))
    for field in ("allowed_actions", "sha_pinning_required", "verified_allowed", "evil/thing@*"):
        assert field in diffs
    assert ars.build_actions_settings()["selected_actions"]["patterns_allowed"][0] in diffs


def test_check_flags_code_scanning_default_setup_that_is_on():
    gh = FakeGitHub()
    gh.state[f"repos/{REPO}/code-scanning/default-setup"] = {"state": "configured", "languages": ["python"]}
    diffs = ars.check(REPO, runner=gh)
    assert any("default setup" in d and "configured" in d for d in diffs)


def test_check_only_reads_code_scanning_default_setup():
    gh = FakeGitHub()
    ars.check(REPO, runner=gh)
    ars.apply(REPO, dry_run=True)
    assert ("GET", f"repos/{REPO}/code-scanning/default-setup", None) in gh.calls
    gh2 = FakeGitHub()
    gh2.set("/rulesets", [])
    ars.apply(REPO, dry_run=False, runner=gh2)
    assert all("code-scanning" not in e for _, e, _ in gh2.calls)


def test_check_flags_disabled_security_features():
    gh = FakeGitHub()
    gh.state[f"repos/{REPO}/private-vulnerability-reporting"] = {"enabled": False}
    gh.state[f"repos/{REPO}/automated-security-fixes"] = {"enabled": True, "paused": True}
    gh.errors[f"repos/{REPO}/vulnerability-alerts"] = ars.GhError("Not Found (HTTP 404)", status=404)
    diffs = "\n".join(ars.check(REPO, runner=gh))
    assert "private-vulnerability-reporting" in diffs
    assert "automated-security-fixes" in diffs
    assert "vulnerability-alerts" in diffs


def test_check_flags_automated_security_fixes_not_enabled_404():
    gh = FakeGitHub()
    gh.errors[f"repos/{REPO}/automated-security-fixes"] = ars.GhError("Not Found (HTTP 404)", status=404)
    assert any("automated-security-fixes" in d for d in ars.check(REPO, runner=gh))


@pytest.mark.parametrize(
    "suffix",
    [
        "",
        "/actions/permissions",
        "/actions/permissions/selected-actions",
        "/code-scanning/default-setup",
        "/actions/permissions/workflow",
        "/actions/permissions/fork-pr-contributor-approval",
        "/private-vulnerability-reporting",
        "/automated-security-fixes",
        "/rulesets",
    ],
)
def test_check_fails_closed_on_gh_error(suffix):
    gh = FakeGitHub()
    gh.errors[f"repos/{REPO}{suffix}"] = ars.GhError("HTTP 403", status=403)
    assert ars.check(REPO, runner=gh)


@pytest.mark.parametrize("garbage", [None, [], "text", 5, {}])
@pytest.mark.parametrize(
    "suffix",
    [
        "",
        "/actions/permissions/workflow",
        "/actions/permissions/selected-actions",
        "/code-scanning/default-setup",
        "/private-vulnerability-reporting",
        "/rulesets",
    ],
)
def test_check_fails_closed_on_unexpected_json_shape(suffix, garbage):
    gh = FakeGitHub()
    gh.set(suffix, garbage)
    assert ars.check(REPO, runner=gh)


def test_check_fails_closed_on_vulnerability_alerts_non_404_error():
    gh = FakeGitHub()
    gh.errors[f"repos/{REPO}/vulnerability-alerts"] = ars.GhError("HTTP 500", status=500)
    assert ars.check(REPO, runner=gh)


def test_check_cli_exit_codes(monkeypatch, capsys):
    gh = FakeGitHub()
    monkeypatch.setattr(ars, "run_gh", gh)
    assert ars.main(["check", REPO]) == 0
    gh.state[f"repos/{REPO}"]["has_wiki"] = True
    assert ars.main(["check", REPO]) == 1
    assert "has_wiki" in capsys.readouterr().out


def test_check_cli_exits_nonzero_when_gh_is_missing(monkeypatch):
    def no_gh(*args, **kwargs):
        raise FileNotFoundError("gh")

    monkeypatch.setattr(subprocess, "run", no_gh)
    assert ars.main(["check", REPO]) == 1


# ------------------------------------------------------------------ diff_settings


def test_diff_settings_empty_when_identical():
    desired = {"a": 1, "b": {"c": [1, 2]}}
    assert ars.diff_settings(copy.deepcopy(desired), desired) == []


def test_diff_settings_ignores_extra_live_fields():
    assert ars.diff_settings({"a": 1, "id": 9, "b": {"c": 1, "d": 2}}, {"a": 1, "b": {"c": 1}}) == []


def test_diff_settings_reports_changed_value_readably():
    diffs = ars.diff_settings({"a": {"b": True}}, {"a": {"b": False}})
    assert diffs == ["a.b: expected False, found True"]


def test_diff_settings_reports_missing_key():
    diffs = ars.diff_settings({}, {"a": {"b": 1}})
    assert len(diffs) == 1 and "a" in diffs[0] and "missing" in diffs[0]


def test_diff_settings_lists_compare_as_sets():
    assert ars.diff_settings({"x": ["b", "a"]}, {"x": ["a", "b"]}) == []
    diffs = ars.diff_settings({"x": ["a", "z"]}, {"x": ["a", "b"]})
    assert any("missing" in d and "'b'" in d for d in diffs)
    assert any("unexpected" in d and "'z'" in d for d in diffs)


def test_diff_settings_type_mismatch_is_a_difference():
    assert ars.diff_settings({"a": "1"}, {"a": 1})
    assert ars.diff_settings({"a": 1}, {"a": True})  # bool is not an int here


def test_diff_settings_non_dict_live_fails_closed():
    assert ars.diff_settings([], {"a": 1})
    assert ars.diff_settings(None, {"a": 1})


# ----------------------------------------------------------------------- run_gh


class _Completed:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def test_run_gh_builds_command_and_parses_json(monkeypatch):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"], seen["kwargs"] = cmd, kwargs
        return _Completed(stdout='{"enabled": true}')

    monkeypatch.setattr(subprocess, "run", fake_run)
    result = ars.run_gh("PUT", "repos/o/r/thing", {"k": "v"})
    assert result == {"enabled": True}
    cmd = seen["cmd"]
    assert cmd[:2] == ["gh", "api"]
    assert cmd[cmd.index("-X") + 1] == "PUT"
    assert "repos/o/r/thing" in cmd
    assert "--input" in cmd
    assert json.loads(seen["kwargs"]["input"]) == {"k": "v"}
    assert seen["kwargs"].get("shell") in (None, False)


def test_run_gh_get_sends_no_body_and_empty_output_is_none(monkeypatch):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"], seen["kwargs"] = cmd, kwargs
        return _Completed(stdout="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert ars.run_gh("GET", "repos/o/r/vulnerability-alerts") is None
    assert "--input" not in seen["cmd"]


def test_run_gh_raises_with_status_on_failure(monkeypatch):
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: _Completed(1, stderr="gh: Not Found (HTTP 404)")
    )
    with pytest.raises(ars.GhError) as info:
        ars.run_gh("GET", "repos/o/r/x")
    assert info.value.status == 404


def test_run_gh_raises_on_invalid_json(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _Completed(stdout="<html>"))
    with pytest.raises(ars.GhError):
        ars.run_gh("GET", "repos/o/r/x")


def test_run_gh_raises_when_gh_not_installed(monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError("gh")

    monkeypatch.setattr(subprocess, "run", missing)
    with pytest.raises(ars.GhError):
        ars.run_gh("GET", "repos/o/r/x")


# ------------------------------------------------------------------------ CLI


@pytest.mark.parametrize("bad", ["", "no-slash", "a/b/c", "--flag/x", "o/r;rm", "o/r r", "../x"])
def test_cli_rejects_malformed_repo(bad, monkeypatch):
    monkeypatch.setattr(ars, "run_gh", _boom)
    with pytest.raises(SystemExit) as info:
        ars.main(["check", bad])
    assert info.value.code == 2


def test_cli_check_does_not_accept_dry_run():
    with pytest.raises(SystemExit) as info:
        ars.main(["check", REPO, "--dry-run"])
    assert info.value.code == 2
