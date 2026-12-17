# Job Hunt Pipeline

An open-source tool that helps you run a job search: it keeps a tracker of the roles you are
considering, prepares tailored application material, and checks that your CV edits stay truthful.
It is built mainly for AI and ML roles, and is meant to be configurable for other fields.

## Status: early

This project is early. Nothing is hosted yet, and there is no public service to sign up to.
What exists today is the backend toolkit (tracker storage, spreadsheet import and export,
normalisation, a CV guard, a local dashboard) and its tests. The rest is coming:

- a backend rework with sign-in and per-user storage
- a rebuilt UI (React and Vite)
- new features, such as an AI-assisted CV editor and templates for different job types

Expect rough edges and breaking changes until those land.

## How it will work

- Bring your own AI key. Each user supplies their own key for the AI provider they prefer.
  It is not shared with other users.
- Sign in with your own accounts. Each user connects their own accounts and keeps their own
  profile and data.
- The tool only prepares applications. It drafts and organises; you review everything and do the
  final click yourself. There is no auto-apply.

## Run the tests

You need Python 3.12 or newer (the backend uses `enum.StrEnum` and FastAPI, which need 3.11+; CI tests 3.12 and the latest 3.x).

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

## Contributing

Contributions come through forks and pull requests. Only the maintainer, `404-dev-notFound`,
merges. Read [CONTRIBUTING.md](CONTRIBUTING.md) first, and never commit secrets or personal data.
To report a vulnerability, follow [SECURITY.md](SECURITY.md). Everyone taking part is expected to
follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Credits

This project stands on the work of two open-source projects, and plans to port the best parts of
both, keeping their license notices and crediting their authors:

- [career-ops](https://github.com/career-ops-hq/career-ops) by Santiago Fernández de Valderrama (MIT)
- [ai-job-search](https://github.com/ai-job-search-dev/ai-job-search) by Mads Lorentzen (MIT)

Thank you to both authors.

## License

[MIT](LICENSE)
