# Repository settings

The repository settings, rulesets and security features are defined in code in
[`scripts/apply_repo_settings.py`](../scripts/apply_repo_settings.py) and tested in
[`tests/test_repo_settings.py`](../tests/test_repo_settings.py). The code is the source
of truth; this page lists what it enforces. Repository owner: `404-dev-notFound`.

## Commands

Requires the GitHub CLI (`gh`), signed in as a repository admin.

```
# Show the payloads that would be sent. Makes no GitHub call.
python scripts/apply_repo_settings.py apply 404-dev-notFound/job-hunt-pipeline --dry-run

# Apply the settings (writes to GitHub; safe to re-run, it updates in place).
python scripts/apply_repo_settings.py apply 404-dev-notFound/job-hunt-pipeline

# Re-check drift: reads the live settings (GET only) and lists every difference.
python scripts/apply_repo_settings.py check 404-dev-notFound/job-hunt-pipeline
```

`check` exits 0 only when the live state matches. Any difference, `gh` error, missing
permission or unexpected response exits 1, so an unreadable setting is never reported
as "no drift". `apply` never deletes anything.

`apply` writes the two rulesets first (right after listing the existing ones), then the
repository settings, Actions settings and security features. If GitHub rejects a later
call, the default branch is already protected.

## Ruleset `main-protection` (default branch, enforcement: active)

| Rule | Setting |
| --- | --- |
| Pull request required | 1 approving review, code owner review required (`.github/CODEOWNERS`), stale approvals dismissed on new pushes, all review threads resolved, squash merge only, last-push approval not required |
| Required status checks | The checks listed below, each pinned to the GitHub Actions app (`integration_id` 15368) so no other status source can satisfy them, with "branch must be up to date" (strict) on |
| Force pushes | Blocked (`non_fast_forward`) |
| Branch deletion | Blocked (`deletion`) |
| Merge commits | Blocked (`required_linear_history`) |
| Bypass | Repository admin role only, mode "pull request": the admin can merge their own PR without a second reviewer, but a direct push to the default branch is rejected for everyone |

Required status checks (the CI job names): `test (3.12)`, `test (3.x)`, `lint`,
`gitleaks`, `codeql`, `semgrep`, `dependency-review`, `pip-audit`, `workflow-lint`,
`repo-guard`, `compose-policy`, `compose-config`, `hadolint`, `container-build`,
`trivy-config`, `frontend`, `scanner`, `extension`, `notices`. This is the list in the code; `check`
shows whether the live settings match it. `scorecard`, `e2e` and `release` never run for a pull request, so they are not required.
`contrib-linkedin-guest` and `contrib-claude-bridge` run on every pull request, but the owner chose not to require them.
A test derives the job names from `.github/workflows` and fails if any other job is added without being added to
`REQUIRED_CHECKS`, or if a required name no longer matches a job.

## Ruleset `release-tag-protection` (tags matching `refs/tags/v*`, enforcement: active)

Deleting, updating and force-moving a version tag is blocked (`deletion`, `update`,
`non_fast_forward`), with no bypass actor. Creating a new `v*` tag is still allowed.

## Repository settings

| Setting | Value |
| --- | --- |
| Squash merge | allowed |
| Merge commit | not allowed |
| Rebase merge | not allowed |
| Delete head branch on merge | on |
| Issues | on |
| Wiki | off |
| Projects | off |
| Discussions | off |

## Actions settings

| Setting | Value |
| --- | --- |
| Allowed actions | Only selected actions (`allowed_actions: selected`): GitHub-owned actions plus the explicit third-party list below; Marketplace "verified creators" are not trusted automatically (`verified_allowed: false`) |
| SHA pinning | Required (`sha_pinning_required: true`): a workflow step that does not pin an action to a full commit SHA fails |
| Default `GITHUB_TOKEN` permissions | `read` |
| Workflows can approve pull request reviews | no |
| Fork pull request workflows | approval required for all outside contributors (`all_external_contributors`) |

Allowed third-party actions (`patterns_allowed`, in `ALLOWED_ACTION_PATTERNS`):
`anchore/sbom-action`, `aquasecurity/trivy-action`, `aquasecurity/setup-trivy` (run by
trivy-action as a nested step), `docker/build-push-action`, `docker/login-action`,
`docker/metadata-action`, `docker/setup-buildx-action`, `gitleaks/gitleaks-action`,
`ossf/scorecard-action` and `sigstore/cosign-installer`, each at any ref (`@*`; the
SHA pin is enforced separately). A test fails when a workflow uses a third-party action
that is not on this list, so adding an action to a workflow means adding it to the list
on purpose. These patterns only take effect on public repositories.

## Code scanning default setup (checked, never written)

The explicit `codeql` workflow is the code scanning setup. GitHub's "default setup"
must stay off: while it is configured, the advanced workflow's SARIF upload is rejected
and the required `codeql` check fails. `check` reads
`GET /repos/{owner}/{repo}/code-scanning/default-setup` and reports a difference unless
`state` is `not-configured`; `apply` does not change it (see the dry-run output).

## Security features

| Feature | State |
| --- | --- |
| Secret scanning | enabled |
| Push protection | enabled |
| Private vulnerability reporting | enabled |
| Dependabot alerts | enabled |
| Dependabot security updates | enabled |

## GitHub REST endpoints used

Field names were checked against the GitHub REST documentation (API version 2022-11-28).

- `POST|PUT /repos/{owner}/{repo}/rulesets[/{id}]`, `GET /repos/{owner}/{repo}/rulesets`
- `PATCH /repos/{owner}/{repo}` (merge settings, feature toggles, `security_and_analysis`)
- `PUT|GET /repos/{owner}/{repo}/actions/permissions` (`enabled`, `allowed_actions`: `all` | `local_only` | `selected`, `sha_pinning_required`)
- `PUT|GET /repos/{owner}/{repo}/actions/permissions/selected-actions` (`github_owned_allowed`, `verified_allowed`, `patterns_allowed`)
- `GET /repos/{owner}/{repo}/code-scanning/default-setup` (`state`: `configured` | `not-configured`)
- `PUT /repos/{owner}/{repo}/actions/permissions/workflow`
- `PUT /repos/{owner}/{repo}/actions/permissions/fork-pr-contributor-approval`
- `PUT /repos/{owner}/{repo}/vulnerability-alerts`
- `PUT /repos/{owner}/{repo}/automated-security-fixes`
- `PUT /repos/{owner}/{repo}/private-vulnerability-reporting`

## Notes

- `has_discussions` is not in the documented `PATCH /repos` schema, but the API accepts
  it (the `gh` CLI uses it). `check` reads it back, so a rejected value shows as drift.
- The admin bypass uses the built-in repository role id `5` (admin; maintain is 2, write is 4). Ruleset bypass
  details are only visible to admins; a token without admin rights makes `check` report
  a difference rather than pass.
- If a setting must change, edit `scripts/apply_repo_settings.py` and its tests, then
  re-run `apply`; do not change settings by hand in the web UI, or `check` will flag
  the drift.
