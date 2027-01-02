# Quickstart

How to install, back up and remove the app on Windows (WSL 2), macOS and Linux. The [README](../README.md) has the
short version and explains what the app does.

## Requirements

- Docker Desktop (Windows via WSL2, macOS) or Docker Engine with the compose plugin (Linux).
  Minimum Docker Engine 26.0 (API 1.45) and Docker Compose 2.26.0: the stack mounts single
  secret files with `volume.subpath`, which older versions reject. Mounting a single *file* this
  way is verified on Engine 29.9.3; on Engine 26-29.8 it is UNVERIFIED.
- About 5 GB of free disk: the images take 1.7 GB, and building them yourself needs the rest.

## Start

```
git clone https://github.com/404-dev-notFound/job-hunt-pipeline.git
cd job-hunt-pipeline
mkdir -p workspace/cv workspace/applications
docker compose up -d --wait
```

Then print your login link and open it in your browser:

```
docker compose exec api python -m jhp.access_main
```

The link signs this browser in. The app removes the token from the address bar at once and never stores it in the page.

On Linux the containers run as uid 10001, so give them the workspace folder once:
`sudo chown -R 10001:10001 workspace`. Docker Desktop on Windows and macOS needs nothing here: it shows the folder
as owned by root inside the containers and lets them write to it.

The `Makefile` has the same commands (`make up`, `make down`, `make logs`).

## The setup wizard

The first visit opens the setup wizard (`/#/setup`). It takes about ten minutes. Every finished step is saved on your
computer, so you can close the page and continue later.

| Step | What you do | Needed? |
|---|---|---|
| Welcome | read and accept the privacy notice | yes |
| AI provider | choose a provider, enter its connection settings, and test the model | yes |
| Apollo contacts | add an Apollo key | optional |
| Your CV | upload a PDF, Word or LaTeX file (or paste LaTeX), then confirm, edit or remove each fact | needed before the first run |
| Jobs you want | job titles, locations, languages, keywords, work permit note | yes |
| Schedule | choose the run times; nothing runs by itself until the last step | yes |
| Job sources | switch all, some or single companies on and off, add an employer's careers page | optional |
| Gmail, Browser extension | set up alert imports, follow-up sending, or browser capture | optional |
| Check and run | check everything, start the first run, switch the schedule on | |

Good to know:

- A Claude subscription is not an API key. The bridge for subscriptions, under "Advanced", is
  EXPERIMENTAL. Use it at your own risk. We have not confirmed that Anthropic permits using a Claude subscription this
  way for this app; check Anthropic's current terms yourself. It is off by default. Read
  [CLAUDE_BRIDGE.md](CLAUDE_BRIDGE.md) first.
- Your key is write-only: after you save it, the page shows only its last four characters.
- Gemini: which models the app uses, and what a free key allows, is in [gemini.md](gemini.md).
- Ollama only does the first quick screening. Use Anthropic, Gemini or a tested OpenAI-compatible model for CV facts, full scoring and drafts.
- A job qualifies when the score you see is at least your minimum score (4.0 unless you change it). A job shown as 4.0
  qualifies; one shown as 3.9 does not.
- The score is checked against the facts you confirmed. A requirement counts as matched only when a confirmed fact
  supports it. The app compares required years, degree and leadership itself: a job that asks for far more than your facts
  show is skipped, and the job page quotes the sentence. Internships count towards required years. So keep the dates of your
  jobs and your degree correct on the facts page.
- When the scoring rules change, jobs are scored once more. A prepared job that is now a Skip goes back to "Below threshold"
  with the reason in its history, and keeps its documents. A job you have already worked on stays where it is.
- Jobs that need your decision are not prepared by themselves, for example when you wrote a work permit note and the
  posting says it does not sponsor visas or is for citizens only. You find them on the Jobs page.
- A posting that says nothing about visas or pay loses no points for it and can be prepared. The job page shows
  "Work authorisation: Check", so ask the employer before you apply. The app never applies for you.
- To change any of this later, open "Setup" in the menu (or Settings, first section). Each part shows its current value and is
  saved on its own. The next run also checks postings it found earlier against changed job titles, places or keywords.
- "Select all" in Job sources turns on every company the app can scan. Companies without a reader, or whose robots.txt
  forbids scanning, stay off; use their careers page link.

## OpenAI-compatible providers

Choose **OpenAI-compatible** in the AI step or in **Settings â†’ AI**. Enter the base URL and the exact model name your service lists, check that the address belongs to the service you intend to use, then save its key and test the connection. Use one model for all AI tasks and paste the URL prefix before `/chat/completions`.

| Service | Base URL |
|---|---|
| OpenRouter | `https://openrouter.ai/api/v1` |
| OpenAI | `https://api.openai.com/v1` |
| Groq | `https://api.groq.com/openai/v1` |
| Together | `https://api.together.ai/v1` |
| LM Studio from Docker Desktop | `http://host.docker.internal:1234/v1` |
| vLLM from Docker Desktop | `http://host.docker.internal:8000/v1` |

For a local server, make sure the worker container can reach it. Use the LAN URL or configure the server to listen on an interface the container can reach. Leave the key empty if the local server has authentication disabled. Remove a previously saved key before testing another host without a key.

The worker sends the key only to the origin you entered. Changing the scheme, host or port requires saving the key for the new origin. Your CV and job postings go to your selected service and may reach an upstream model provider if the service routes requests. Review its retention and training policies.

The app asks for structured JSON and validates and repairs model output. Model IDs are free text. If scoring or drafting fails the JSON check, choose a model with better structured output support. Before sending a request, the app reserves the estimated cost of the request and a possible repair. The standard OpenRouter endpoint uses [model-specific prices](../backend/jhp/llm/catalog.json) for exact matches. Unknown models and unpriced aliases use a fallback estimate. For completed requests at that endpoint, the ledger uses [OpenRouter's reported cost](https://openrouter.ai/docs/cookbook/administration/usage-accounting) when available. Activity shows which prices were used. Earlier runs keep their original amounts.

With a compatible provider, the app screens up to three new jobs per run. If a job with a description already awaits detailed scoring, it gives that queue priority and defers new screening. Jobs with fewer than 300 characters of description wait for text before paid screening. Use **Jobs > Import posting** to supply text or a verified official posting URL.

## Schedule a follow-up

1. Open a job, record it as **Applied**, and add a hiring contact. Add their email for Gmail or their profile URL for LinkedIn.
2. For **Gmail automatic reply**, enable follow-up sending in **Setup â†’ Gmail** and connect or reconnect to grant read and send access. Open the original email in Gmail Sent, use **Show original**, and copy its **Message-ID**.
3. On the job page, choose the channel and contact, enter the due time, and confirm that you already reached out. Gmail checks the sent message, recipient, and thread before drafting and checks the thread again before sending. Later activity in that thread suppresses the scheduled reply. The app cannot detect replies in a different thread or channel.
4. For **LinkedIn draft**, record any reply you receive before the due time. When the draft is ready, copy it and send it from LinkedIn, then mark it sent. The LinkedIn Messages API is available to approved partners. [LinkedIn Messages API](https://learn.microsoft.com/en-us/linkedin/shared/integrations/communications/messages).
5. Use the jobâ€™s **Timeline** to see when each recorded action happened. If Gmail delivery is unconfirmed, check Gmail Sent before recording the outcome. An unconfirmed send is never automatically repeated.

Follow-ups run when the worker is available. The computer and Docker must be running for an on-time send. The AI drafts from the posting and confirmed CV facts. Gmail thread contents stay out of the AI request.

## Job boards

**Setup â†’ Job sources** and **Settings â†’ Sources** offer these opt-in scans. The existing employer careers scanner and alerts continue to work. The directory also exposes the existing Michael Page UAE scanner.

| Board | Source |
|---|---|
| We Work Remotely | [Public RSS feed](https://weworkremotely.com/remote-job-rss-feed) |
| Remote OK | [Public API](https://remoteok.com/api) |
| Himalayas | [Public jobs API](https://himalayas.app/api) |
| Remotive | [Public RSS feed](https://remotive.com/remote-jobs/feed) |
| Y Combinator Work at a Startup | [Public YC jobs pages](https://www.ycombinator.com/jobs/location/remote) |
| Working Nomads | [Public exposed jobs feed](https://www.workingnomads.com/api/exposed_jobs/) |
| Jobicy | [Public jobs API](https://jobicy.com/jobs-rss-feed) |
| Real Work From Anywhere | [Public RSS feed](https://www.realworkfromanywhere.com/rss-feeds) |
| 4 Day Week | [Public jobs API](https://4dayweek.io/developers) |
| Hasjob | [Public Atom feed](https://hasjob.co/feed) |

The 50-board directory also covers LinkedIn, Indeed, Glassdoor, Wellfound, and the other requested worldwide, Gulf and India boards. For a board without an enabled scan, open the site, then use **Jobs â†’ Import posting** to queue a job URL or pasted posting text. You can also capture a posting with the optional extension where the site permits it. Remote.comâ€™s public jobs board has closed. Remote Rocketship offers a separate paid API. [Remote.com Jobs](https://remote.com/jobs), [Remote Rocketship API](https://www.remoterocketship.com/api-docs/).

Normal scans include postings from the last 10 days and postings without a date. A longer window can bring in more results, but your title, location and other filters still apply. If robots.txt denies access, the app pauses the source. If the rules are temporarily unreadable, the app waits before checking again and skips the listings until access is allowed.

### Import alerts by email

LinkedIn, Indeed and Glassdoor have no automatic scanner here. **Setup > Gmail alerts** accepts exact sender addresses for LinkedIn, Indeed, Wellfound and HiringCafe. For Google Alerts, use an RSS feed when available or add `googlealerts-noreply@google.com`. Only recognized job links to those four boards are imported from Google Alerts email. The parser decodes Google links locally and discards unrecognized destinations. Adding an email sender does not grant permission to scan a site.

The Activity page shows counts of messages checked, sender matches, untrusted messages, unsupported templates, messages without recognized links and postings received. Gmail checks new mail since the saved position. Connecting a new template does not replay old messages.

## See what the app is doing

Open *Activity* in the menu. It lists every run. Open one to see its stages, the result of each job source (read, partly
read, empty, not read, and why), how many postings your profile filtered out and for which reasons, and the AI use. After
*Run scan now* the notification links to the run, and the page updates by itself until the run ends.

## What runs

| Service | Image | Network | Holds |
|---|---|---|---|
| `init` | app | none | creates `master.key` and `scanner.token` once, then exits |
| `edge` | edge | `front` + `apinet` | the only published port, `127.0.0.1:8765`; relays raw TCP to the api, holds nothing |
| `api` | app | `apinet` (internal) | the web app and API; no network route out (internal network), `master.key` only |
| `worker` | app | `core` (internal) + `egress` | scheduler and pipeline; the only Python service with internet |
| `scanner` | scanner | `core` (internal) + `egress` | fetches public postings; sees only its own token |
| `render` | render | none | compiles LaTeX from the spool volume |

The api's "no outbound calls" is enforced by the network (`apinet` is `internal: true`) and,
as a second layer, by `scripts/check_egress.py` in CI. Caveat on Docker Desktop: containers that
do have internet (worker, scanner) can also reach the published port through the host gateway
(`host.docker.internal`), so the app must not trust a request just because it reached
`127.0.0.1:8765`. See `docs/threat-model.md`.

All services run as a non-root user with a read-only root filesystem, no Linux
capabilities and `no-new-privileges`. Data lives in the named volumes `jhp_data`,
`jhp_secrets` and `jhp_spool`; your CV and generated files live in `./workspace`.

Never change the port line to `0.0.0.0:8765`: that would expose your CV and keys to your network.

## Stop and remove

```
docker compose down        # stop, keep your data
docker compose down -v     # stop and delete all app data and keys
```

The README lists every step to [remove everything](../README.md#back-up-upgrade-remove), including the `workspace`
folder, which these commands do not touch.

## Back up and restore

A full backup needs three things: the volume with your data, the volume with the encryption key, and the `workspace`
folder. The backup file holds your data **and** the key that opens it, so store it somewhere safe.

Run these commands in the project folder. In Windows PowerShell they work as written. In Git Bash, put
`MSYS_NO_PATHCONV=1` in front of each `docker run`.

```
docker compose stop
docker run --rm -v jhp_jhp_data:/b/jhp_data:ro -v jhp_jhp_secrets:/b/jhp_secrets:ro -v "${PWD}:/out" debian:trixie-slim tar czf /out/jhp-backup.tgz -C /b .
docker compose start
```

Move `jhp-backup.tgz` out of the project folder and copy the `workspace` folder next to it.

To restore on a new computer, or after `docker compose down -v`, put `workspace` and `jhp-backup.tgz` back in the
project folder and run:

```
docker compose create
docker run --rm -v jhp_jhp_data:/b/jhp_data -v jhp_jhp_secrets:/b/jhp_secrets -v "${PWD}:/in:ro" debian:trixie-slim tar xzpf /in/jhp-backup.tgz -C /b
docker compose up -d --wait
```

Restore only into empty volumes, and always restore both together. The app refuses to start when the key does not
belong to the data. Your old login link works again after a restore.

## Keep the key in your own folder (Linux)

By default the encryption key lives in the Docker volume `jhp_secrets`. On Linux you can keep it in a folder of your
choice instead, for example on an encrypted disk. Do this before the first start:

1. Create the folder. Only the app's user may read it:

   ```
   sudo install -d -o 10001 -g 10001 -m 0700 /srv/jhp-secrets
   ```

2. Create `compose.override.yaml` in the project folder. Docker Compose reads it by itself, and git ignores it:

   ```yaml
   volumes:
     jhp_secrets:
       driver: local
       driver_opts:
         type: none
         o: bind
         device: /srv/jhp-secrets
   ```

3. Start the app as usual. It creates `master.key` and `scanner.token` in that folder.

`docker compose down -v` does not delete files in your own folder. Delete them yourself when you remove the app.

This does not work with a Windows or macOS folder: file permissions there look open to everyone, and the app refuses
a key that others can read.
