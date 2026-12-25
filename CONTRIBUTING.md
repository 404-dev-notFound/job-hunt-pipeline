# Contributing

Thanks for helping. This is how changes get into the project.

## Workflow

1. Fork the repository to your own GitHub account.
2. Create a branch in your fork for one change (`fix-tracker-import`, `add-cv-check`).
3. Make the change, with tests, and commit it using a short conventional message
   (`fix: ...`, `feat: ...`, `docs: ...`, `test: ...`, `chore: ...`).
4. Open a pull request against `main` and fill in the template.
5. Wait for the checks to pass and for review. Respond to review comments by pushing more commits.

Only the maintainer (`404-dev-notFound`) merges. Nobody else, including contributors with write
access, can push to `main` directly.

## Required checks

All of these must pass before a pull request is merged:

- `test (3.12)` and `test (3.x)`: the backend tests on the oldest and newest supported Python
- `lint`: code style and static checks
- `gitleaks`: secret scanning
- `codeql`: code scanning
- `semgrep`: pattern-based security scanning
- `dependency-review`: blocks newly added vulnerable dependencies
- `pip-audit`: audits Python dependencies for known vulnerabilities
- `workflow-lint`: checks the GitHub Actions workflows themselves
- `repo-guard`: blocks personal data and forbidden files
- `compose-policy`: compose and Dockerfile hardening rules on the rendered project, plus rejected mutations
- `compose-config`: `docker compose config` validates `compose.yaml`
- `hadolint`: Dockerfile lint
- `container-build`: builds every image (no push), Trivy-scans them, smoke-tests the stack and its runtime hardening
- `trivy-config`: Trivy misconfiguration scan of the Dockerfiles
- `frontend`: UI install from the lockfile, typecheck, tests, build, no third-party URLs in the bundle
- `scanner`: scanner sidecar tests, `npm audit`, licence allow-list
- `extension`: browser extension lint and unit tests
- `notices`: trademark, NOTICE and "api makes no outbound calls" checks

The tools in `contrib/` have their own checks, which run on every pull request but are not required by GitHub:

- `contrib-linkedin-guest`: unit tests of the opt-in `contrib/linkedin-guest` tool (no dependencies, no network)
- `contrib-claude-bridge`: unit tests of the opt-in `contrib/claude-bridge` tool (fake `claude`, no dependencies, no network)

Which checks GitHub itself enforces is a repository setting. The maintainer merges only when every check on the pull request is green,
whether GitHub enforces it or not.

If a check fails, fix the cause. Do not ask for the check to be skipped.

Two workflows never run for a pull request: `e2e` (weekly, and by hand) and `release` (only for a version tag; by hand
it is a dry run that publishes nothing). If you change the pipeline, run `python tests/e2e/run_e2e.py` yourself. It
needs Docker and no AI key.

The `frontend` bundle check allows only URL strings listed one by one in `scripts/bundle_url_allowlist.json` (vendored libraries' error-message links and similar text the browser never fetches). To propose an entry, add the exact string, its regex context, the npm library and a one-line reason in your pull request; the owner reviews every change, and entries that stop matching must be removed. Policy details are in the header of `scripts/check_bundle_urls.py`.

## Never commit secrets or personal data

This repository is public, and git history is permanent. Never commit:

- API keys, tokens, passwords, `.env` files, or private keys
- CVs or resumes, cover letters, or anything from a real application
- tracker spreadsheets or databases (`.xlsx`, `.db`) or the `applications/` folder
- email addresses, phone numbers, or other contact details of real people
- logs or screenshots that show any of the above

Use obviously fake data in tests and examples. If you commit something sensitive by mistake, say so
in the pull request right away so it can be handled; deleting it in a later commit does not remove
it from history, and any exposed key must be revoked.

## Running the tests locally

```
python -m pip install -r requirements-dev.txt -r backend/requirements.txt
python -m pytest tests
cd backend
python -m pytest -m "not slow"
cd ..
ruff check backend scripts tests
```

`python -m pytest tests` runs the repository policy tests; the backend run skips the tests that
compile LaTeX. Those are marked `slow` and need `pdflatex`; run `python -m pytest -m slow` in
`backend` if you have it installed.

## Code from other projects

Copy only code whose licence allows it (MIT, BSD, Apache-2.0 or similar). Start the file with a comment that says
`Derived from <project> (c) <author>, <licence>`, list the file in [NOTICE](NOTICE), and put the licence text in
`third_party/<name>/LICENSE`. The `notices` check fails when one of these is missing.

## Reporting problems

- Bugs and ideas: open an issue using the templates.
- Security problems: do not open an issue. Follow [SECURITY.md](SECURITY.md).

By contributing you agree that your contribution is licensed under the project's [MIT license](LICENSE)
and that you will follow the [Code of Conduct](CODE_OF_CONDUCT.md).
