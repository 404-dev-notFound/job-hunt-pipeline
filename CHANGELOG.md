# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and versions follow [Semantic Versioning](https://semver.org/). Before 1.0.0, any minor version may break things.

The release workflow refuses a tag that has no section here.

## [0.1.0] - unreleased

First version meant for people other than the author. Draft: the date is set when the tag is made.

### Added

- **Local stack.** `docker compose up` starts six small services: `init`, `edge`, `api`, `worker`, `scanner` and `render`.
  One port is published, on `127.0.0.1` only. Only `worker` and `scanner` can reach the internet. All services run as a
  non-root user, with a read-only file system and no Linux capabilities.
- **Web app** served by the stack itself: Today, jobs table and board, job detail with drafts and CV changes, CV facts,
  insights, runs, settings and privacy. It loads nothing from other sites.
- **Setup wizard** for the first start: privacy points, AI provider, CV facts, jobs you want, run times and job sources.
- **Login link.** Every data route needs an access token, which you print on your own machine and can rotate.
- **AI providers.** Anthropic and Gemini with your own API key; Ollama on your own machine for the first screening step.
  Spend limits, a usage ledger and a key test are built in.
- **Experimental Claude CLI bridge**, off by default and at your own risk. We have not confirmed that Anthropic permits
  this use. Read `docs/CLAUDE_BRIDGE.md` first.
- **CV pipeline.** Your CV (PDF, Word or LaTeX) becomes a list of facts that you confirm. Tailored CVs are built from
  confirmed facts only, checked by a guard, and compiled to PDF in a container without network.
- **Drafts** of screening answers and outreach messages. Nothing is ever sent or submitted.
- **Job sources.** A scanner for public job boards with an included list for the United Arab Emirates, pasted postings, single posting
  links, RSS and Google Alerts, CSV import, and optional read-only Gmail alerts with your own Google client.
- **Optional contact lookup** with your own Apollo key.
- **Browser extension** (off by default) that saves the job page you are looking at when you click it.
- **Scoring.** Fixed rules first, then a cheap screening step, then a five-part evaluation with quoted evidence.
- **Scheduler** with your own run times, catch-up after sleep, and limits on retries.
- **Your data.** API keys encrypted at rest, a log of the hosts the app contacted, daily database backups, export to a
  zip file and "delete everything".
- **Activity page.** Every run with its stages, what each job source returned, why postings were filtered out and what the AI
  cost, in plain words. A running scan is shown live, and *Run scan now* links to it. Details per source are kept for the
  newest 50 scans.
- **Log by run.** Settings, Privacy and data groups the outside connections by run.
- **Release workflow** that builds, scans, signs and publishes the images for `linux/amd64` and `linux/arm64`.

- **Change your setup at any time.** A "Setup" entry in the menu, and the first section of Settings, list every part of the
  setup with its current value. Open one, change it and save; the rest stays as it is.
- **Job sources you can manage.** Search, filter by status, sector, region or job site type, select all or none (or only the
  companies listed), undo, and turn companies on again that the app switched off after repeated failures. Every company
  says in plain words what state it is in and links to its careers page.

### Fixed

- **Job boards are read to the end.** Every scan stopped after three pages of a board, on most providers without saying
  so. Boards are now read whole, within fixed limits on requests, time and size (`scanner/README.md` lists them). If a
  board is still cut short, the run note names it with the number of postings read and the reason. A page that fails late no
  longer throws away the pages before it, a `429` pauses all requests to that host for as long as it asks, and a source
  the scan had no time for no longer counts as broken.
- **Changing the AI provider with automatic runs on** no longer fails in the setup screens.
- **CVs from a PDF or Word upload** now hold every confirmed fact, are tailored, and always come out as a PDF named after
  you and the job. Before, most fields were blank and no PDF was made. To repair jobs that are already prepared, run
  `docker compose exec worker python -m jhp.cv.regenerate` (add `--tailor` to use the AI again).
- **One page for short careers.** A CV made from your facts now fits its page target: the layout gets tighter first, then the
  least important facts are left out, and the CV page names them. No wording is changed.

- **A changed profile** now also applies to postings found earlier. Before, a posting rejected under the old titles, places or
  work modes was never looked at again. The next run does this once per change; `docker compose exec worker python -m
  jhp.pipeline.refilter` does it at once.
- **Job sources are not switched off for a passing problem any more.** A network error, a timeout or a server error only makes
  the app wait longer before the next try (6 hours up to 3 days). Only a board that is gone, a site that asks for a login or a
  robots.txt that says no switches a source off after five times. When many sources fail together, the app takes it for a
  problem with your own connection, counts nothing and says so in the run. Sources that an older version switched off for a
  passing problem come back at the next start; `docker compose exec worker python -m jhp.sources.recover --dry-run` lists them.
- **"Empty" now means that a board has no openings.** A board whose openings are all older than the scan window is shown as
  reachable with the reason "no recent postings", and every source that is not scanned has a reason.
- **More of the included UAE sources work**: 162 of 241 are scanned (147 before), among them the Dubai government job portal,
  RTA, ENEC, Borouge, Alshaya, Accor, Apple, Siemens, Arada and Chalhoub.
- **robots.txt is checked before the JSON requests to a careers site too**, not only before its pages. Boards that can only be
  read through an address their robots.txt closes (National Bank of Fujairah, Aramex, Fertiglobe, Core42, Standard Chartered, L'Oréal)
  are therefore not scanned any more; open them in your browser.

### Known limits

See "Known limits" in the README.
