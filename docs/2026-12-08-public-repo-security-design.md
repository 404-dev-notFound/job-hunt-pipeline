# Project 1: Public repo with PR-only governance and security CI/CD

Status: draft for the maintainer's approval (2026-12-08). Part of a four-project effort; this is the first.

## Intent and why

The maintainer's personal job pipeline (the private pipeline folder) becomes an open-source tool that about 10
friends use, mostly for AI/ML roles but configurable for other fields. Friends improve it through public
pull requests; the maintainer is the only person who reviews and approves. It will later be hosted on Oracle's free
tier. Security is the stated priority, so the repo, its settings and its CI are built before any feature work.

## The four projects, in order

1. **This one:** clean public repo, PR-only governance, security CI/CD.
2. Multi-user backend (FastAPI + Postgres): sign-in, per-friend encrypted AI key, per-friend profile and schedule, server scheduler replacing the Claude Desktop task.
3. UI/UX rebuild in React/Vite using Motion, Kokonut UI, BKLit UI, with Hallmark, Astryx, Hairline and Unslop as design inputs.
4. New features (AI CV editor on top of `cv_guard.py`, generic job-type templates, optional Manus-built backend pieces).

## Goals

- A public GitHub repo under the maintainer's account (`404-dev-notFound`) containing **no personal data of the maintainer's and no history from the private folders**.
- Nobody but the maintainer can change `main`. Everyone else contributes by fork + PR; the maintainer reviews and merges.
- Every PR runs automated security and quality checks, and merging requires them to pass.
- Fork PRs can never reach secrets or write to the repo.
- Contributors can see how to propose changes and how to report a vulnerability privately.

## Non-goals

- Deploying to Oracle (later work). The release workflow is scaffolded only far enough to build, scan and attest a container image once a service exists (project 2).
- Any new product feature, UI work, or backend rewrite.
- Porting code from `career-ops` or `ai-job-search` (both MIT, third-party). The maintainer's decision (2026-12-08): take the best part of both. That happens in project 2, after a side-by-side review of the two repos decides what is worth keeping; ported files keep their MIT notices and a `NOTICE` file credits the authors. Project 1 only credits both projects in the README.

## Anti-goals (failure even if it technically works)

- Any of the maintainer's CV text, phone, email, tracker workbook, `applications/` content, contacts or run logs appearing in the repo or its history.
- A moment where `main` is unprotected while the repo is public.
- A workflow that runs untrusted fork code with secrets or a write token (`pull_request_target` misuse).

## Constraints

- GitHub Free, public repo: rulesets, secret scanning with push protection, CodeQL, Dependabot and dependency review are available at no cost. Private vulnerability reporting is a repo setting.
- Single maintainer: GitHub does not let an author approve their own PR, so the ruleset must let the maintainer (repo admin) bypass the approval requirement for the maintainer's own PRs while still requiring checks. Friends' PRs always need the maintainer's approval.
- Windows host with Git Bash; GitHub CLI already authenticated as `404-dev-notFound`.

## Approaches considered

| Decision | Options | Chosen (my call unless noted) |
|---|---|---|
| How to publish | (a) make `pipeline/.git` public; (b) rewrite history with filter-repo; (c) fresh `git init` of a sanitized copy | **(c)** History and fixtures contain the maintainer's data (`tests/fixtures/base_cv.tex` is his real CV; ten tracked files mention his name or contacts). A clean start is the only way to be sure. |
| Branch protection | classic rules vs rulesets | **Rulesets**: layered, bypass list, and can require checks, signed commits and linear history. |
| Layout | mirror current folder vs target monorepo | **Target monorepo**: `backend/` (sanitized pipeline code + tests), `frontend/` (empty placeholder), `docs/`, `.github/`. CI has real code and 8 test files to run from day one. |
| License | MIT / Apache-2.0 | **MIT**, matching the two upstream projects. |
| Repo name | open | **`job-hunt-pipeline`** (matches the existing task name). The maintainer can rename. |

The maintainer chose the overall architecture (Python API + React frontend, option A). The rows above are my calls within it.

## Design

### 1. Clean repo contents

Copy only tracked files from `pipeline/`, then sanitize:
- Drop `RUNBOOK.md` (Claude-agent specific, hardcodes the maintainer's phone, email, LinkedIn, GitHub and paths) and the empty `pre-log.json` / `post-log.json`.
- Replace `tests/fixtures/base_cv.tex` with a synthetic CV for an invented person; update tests and code constants that mention the maintainer's name or contacts (`cv_guard.py`, `excel_io.py`, `launch_page.py`, `master_tracker.py`, `tests/test_cli.py`, `test_cv_guard.py`, `test_launch_page.py`, `dashboard/static/styles.css` were flagged by a grep for his name, phone and emails; the builder re-greps after changes).
- `.gitignore` excludes `data/`, `*.db`, `*.xlsx`, `applications/`, `*.pdf`, `.env*`, `.coverage`, caches.
- **Pre-publish PII gate:** a local-only denylist (the maintainer's name, phone, email addresses, employer names) kept outside the repo, scanned over the working tree before the first commit and the first push. The scan must pass with zero hits.

### 2. Governance files

`LICENSE` (MIT), `README.md` (what it is, status, how to contribute), `CONTRIBUTING.md` (fork, branch, PR, checks, no secrets or personal data in PRs), `SECURITY.md` (private vulnerability reporting via GitHub), `CODE_OF_CONDUCT.md`, `CODEOWNERS` (`* @404-dev-notFound`), PR template with a checklist (tests, no personal data, no new secrets), issue templates, `dependabot.yml` (pip, npm, github-actions, docker; weekly).

### 3. Repo settings (applied with `gh api`, exported to `docs/repo-settings.md` for reproducibility)

- Public, issues on, wiki/projects/discussions off, merge commits off (squash only), auto-delete head branches.
- **Ruleset on `main` (and tags `v*`):** require PR; 1 approving review from a code owner; dismiss stale approvals; require conversation resolution; require status checks (the CI jobs below), up-to-date branch; block force-push and deletion; linear history. Bypass list: repo admin (the maintainer) only.
- Actions: default `GITHUB_TOKEN` read-only; Actions cannot create or approve PRs; fork PR workflows require the maintainer's approval for all outside contributors; only GitHub-owned and explicitly listed actions allowed, all pinned to commit SHAs.
- Security features on: secret scanning + push protection, private vulnerability reporting, Dependabot alerts and security updates, code scanning default off in favor of the explicit CodeQL workflow.

### 4. CI (runs on `pull_request` and on push to `main`; never `pull_request_target`)

Each workflow declares least-privilege `permissions:`; third-party actions pinned by SHA.
- **Test:** `pytest` with coverage gate (start at the current level, ratchet toward 80%), Python 3.10 and latest.
- **Lint/type:** ruff; mypy on `backend/` once types exist (non-blocking at first).
- **Secrets:** gitleaks over the full diff and history.
- **SAST:** CodeQL (Python, JavaScript/TypeScript) and Semgrep with community rules.
- **Dependencies:** `dependency-review-action` on PRs (fail on high severity or disallowed licenses); `pip-audit` and OSV-Scanner on schedule and PRs.
- **Workflow lint:** zizmor (and actionlint) on `.github/**`, to catch injection and permission mistakes in CI itself.
- **PII guard:** a repo-level check that fails if `*.xlsx`, `*.pdf`, `.env*`, `*.db` or a `data/` directory is added.
- **Scorecard:** OpenSSF Scorecard weekly, results to the code-scanning tab.
- **Containers (when a Dockerfile exists):** hadolint, Trivy image scan, SBOM via Syft.

### 5. CD scaffold

On a `v*` tag: build the image, scan it, generate SBOM, publish to GHCR with provenance attestation and keyless signature, using only the OIDC token, no stored secrets. Disabled until project 2 adds a Dockerfile. Oracle deployment is out of scope.

## Success criteria (verified, not assumed)

1. A scan of the new repo (tree and history) finds zero hits against the maintainer's denylist.
2. A direct push to `main` from the maintainer's own account is rejected; the maintainer merging their own PR with green checks works via the bypass.
3. A throwaway second GitHub account (or a fork) opens a PR: the workflows wait for the maintainer's approval, run without secrets, and the PR cannot merge without the maintainer's review.
4. Pushing a fake API key is blocked by push protection, and a PR adding a fake key fails gitleaks.
5. All required checks run green on the seeded code; `docs/repo-settings.md` matches the live settings from `gh api`.

## Steps that need the maintainer's explicit go-ahead at execution time

Creating the public repository (outward-facing and hard to undo). Rulesets and CodeQL do not work on private repos on GitHub Free, so a private dry run cannot validate them. The order is therefore:

1. Locally: build and sanitize the tree, run the PII gate (criterion 1) and run the tests, linters and scanners that work offline.
2. With the maintainer's go-ahead: create the **empty** public repo with no code, only the settings, security features and ruleset from section 3 (and `LICENSE`/`SECURITY.md` if needed to enable features).
3. Push the seeded content on a branch and open a PR; CI must run green and the maintainer merges it through the ruleset. Nothing reaches `main` outside the ruleset, and no code is public before the protections exist.
4. Run criteria 2 to 5 against the live repo.

Criterion 3 needs a second GitHub account that is not the maintainer's. If none is handy, the first friend's PR is the test; until then the ruleset and Actions settings are verified by reading them back through `gh api`.

## Left to the builder

Exact action versions and SHAs, scanner rule tuning, the coverage starting number, workflow file names, the synthetic CV's content, and how to word the CONTRIBUTING text.
