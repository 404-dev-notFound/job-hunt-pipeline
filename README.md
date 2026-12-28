# Job Hunt Pipeline

A job-search assistant that runs on your own computer. It looks for jobs, compares them with your CV, and prepares
what you need to apply: a tailored CV, answers to common questions, and message drafts. You make the final click to submit the application and track follow-ups from its job page.

It was built for AI and ML roles. Templates for software, data, product, design, marketing and finance are included,
and you can describe any other job in your own words.

**Status: early (0.1.0, not released yet).** It works from start to finish in our automated test, but few people have
used it. Expect rough edges.

## What it never does

- You submit applications and send LinkedIn messages yourself. Gmail sends a follow-up only after you enable sending and schedule it for a specific job.
- It never invents facts for your CV. It uses only facts that you confirmed.
- It never sends your data to the author. There is no account, no server of ours, no tracking and no crash reports.
- It never logs in to job sites, types passwords or solves CAPTCHAs.

Your data stays on your computer, except for what the app must send to do its work. That is: parts of your CV and the
job postings go to the AI provider **you** choose, and page requests go to job sites. If you switch on Apollo or Gmail,
it talks to those too. The Privacy page in the app lists the hosts it contacted. Two cases are
not in that list yet: the first check of a careers page you add, and a pasted link that could not be loaded.

## Quickstart (about 5 minutes, plus the first download)

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) (Windows, macOS) or Docker Engine 26 or newer with Compose 2.26 or newer
(Linux), and about 5 GB of free disk space.

1. Get the project and start it:

   ```
   git clone https://github.com/404-dev-notFound/job-hunt-pipeline.git
   cd job-hunt-pipeline
   mkdir workspace
   docker compose up -d --wait
   ```

   On Linux, run `sudo chown -R 10001:10001 workspace` before the last line.
   If no ready-made image is available, Docker builds the images itself. That takes several minutes, once.

2. Print your login link and open it in your browser:

   ```
   docker compose exec api python -m jhp.access_main
   ```

   Treat this link like a password. It opens your copy of the app.

3. Follow the setup wizard. It asks for your AI provider, your CV, the jobs you want and the times to run. Then it
   starts the first run.

More detail: [docs/quickstart.md](docs/quickstart.md).

## Choose your AI

Bring your own AI key. It is yours, you pay the provider directly, and nobody else can use it.
**A Claude subscription is not an API key.** Claude Pro and Max do not include API access.

| Way | What you need | Good to know |
|---|---|---|
| **Your own API key** (recommended) | a key from the [Claude Console](https://platform.claude.com/) or [Google AI Studio](https://aistudio.google.com/) | Does everything. Set a spend limit in the app and also at the provider. On Google's free tier, Google may use your prompts to improve its products. |
| **OpenAI-compatible** | an API base URL, model name, and API key if required | Works with Chat Completions endpoints such as OpenRouter, OpenAI, Groq, Together, LM Studio and vLLM. [Connection settings and privacy](docs/quickstart.md#openai-compatible-providers). |
| **Ollama** on your computer | [Ollama](https://ollama.com/) running, with a model pulled | Free and private, but it only does the first quick screening. Reading your CV, scoring in depth and writing need one of the other ways. |
| **Claude CLI bridge** (experimental) | the `claude` command, logged in with your subscription | EXPERIMENTAL. Use it at your own risk. We have not confirmed that Anthropic permits using a Claude subscription this way for this app; check Anthropic's current terms yourself. It is off by default. Read [docs/CLAUDE_BRIDGE.md](docs/CLAUDE_BRIDGE.md) first. |

**Free Gemini keys:** Google may use what the app sends, including your CV and the job texts, to improve its products. A key from a
project with billing enabled does not have this, so prefer one for your CV. Free keys also have low daily limits: see
[docs/gemini.md](docs/gemini.md).

The costs shown in the app are estimates. The provider's own page is the truth.

## Job boards and follow-ups

In **Settings â†’ Sources**, turn on public scans for We Work Remotely, Remote OK, Himalayas, Remotive, Y Combinator, Working Nomads, Jobicy, Real Work From Anywhere, 4 Day Week and Hasjob. The directory covers 50 boards and links to sites you can browse and import from manually. [Sources and import methods](docs/quickstart.md#job-boards).

After applying, add a hiring contact and schedule a follow-up on the job page. The timeline records application statuses, contact changes, and follow-up activity with timestamps. LinkedIn drafts are ready to copy when due. Gmail can send a reply in an existing thread after you grant send access. [Set up follow-ups](docs/quickstart.md#schedule-a-follow-up).

## Where things are kept

| What | Where |
|---|---|
| Jobs, CV facts, settings, history | Docker volume `jhp_jhp_data` (named `jhp_data` in `compose.yaml`) |
| The key that encrypts your API keys | Docker volume `jhp_jhp_secrets` (named `jhp_secrets` in `compose.yaml`) |
| Your CV files, tailored CVs and drafts | the `workspace` folder in the project |

Your API keys are stored encrypted. The app shows only the last four characters. The encryption key sits in a separate
volume on the same computer. This protects you if someone gets a copy of the database. It does not protect you from
someone who can use Docker on your computer.

On Linux you can keep the encryption key in a folder that you choose, for example on an encrypted disk. See
[Keep the key in your own folder](docs/quickstart.md#keep-the-key-in-your-own-folder-linux).

## Back up, upgrade, remove

**Back up.** The app copies its database once a day and keeps the newest 7 copies. They are in the same Docker volume,
so they do not help if the volume or the disk is lost. For a real backup, follow
[Back up and restore](docs/quickstart.md#back-up-and-restore). You can also press *Export* on the Privacy page to get
a zip file with your data. The export has no keys in it, and the app cannot read it back in.

**Upgrade.** Make a backup first, then:

```
git pull
docker compose pull
docker compose up -d --wait
```

If `docker compose pull` says that an image was not found or access was denied, run `docker compose build` instead.

**Stop, and keep your data:** `docker compose down`

**Delete everything:**

1. In the app, open Settings, Privacy, and press *Delete everything*. This empties the database and the CV and
   application folders.
2. Run `docker compose down -v --rmi all`. This removes the volumes, the encryption key and the images.
3. Delete the project folder, and your own backups and exports.
4. Delete the API keys at your provider.

## Notes for Windows

- Use Docker Desktop with WSL 2, which is its default.
- The app runs only while your computer is awake and Docker is running. To have it start by itself, turn on *Start Docker Desktop
  when you sign in*. After a sleep, the app catches up with one run.

## Security in plain words

What we protect against, and how:

- **Other people on your network.** The app listens only on your own computer (`127.0.0.1`). Never change that to
  `0.0.0.0`: it would show your CV to your network.
- **Other websites open in your browser.** Every request for your data needs a login token, and every change must come
  from the app's own address.
- **Tricks hidden in job postings.** Postings are treated as text, never as instructions. The AI has no tools: it cannot
  open files, browse or send anything. Its CV changes are checked against your confirmed facts.
- **A break-in through one part.** The app is split into small containers with few rights. The one with the web page
  has no way out to the internet, and the one that makes PDFs has no network at all.

What we do not protect against:

- Someone who already controls your computer or your Docker.
- What your AI provider does with the text you send. Read its privacy terms.
- **CV templates you do not trust.** LaTeX is a programming language. The part that turns LaTeX into PDF
  runs under the same user as the folder with waiting documents. We block the known tricks, but a hostile template could perhaps
  read another of your own waiting CVs. We accept this risk for now. **Use only templates that you wrote or trust.**

Details: [docs/threat-model.md](docs/threat-model.md). To report a problem privately: [SECURITY.md](SECURITY.md).

## Known limits

- The full automated test uses a pretend AI and a pretend job scanner. Real providers and real job sites can behave differently.
- The included employer list covers the United Arab Emirates only (241 entries; 162 are switched on, the rest cannot be read automatically or safely).
  Elsewhere, add careers pages, RSS feeds or single links yourself.
- A run checks enabled sources and keeps recent postings. The Activity page reports sources that hit a page limit, returned partial results, or could not be read.
- LinkedIn, Indeed and similar sites are not scanned. The optional tools for them can break those sites' rules; read
  their warnings in [extension/README.md](extension/README.md) and [contrib/README.md](contrib/README.md).
- A PDF or Word CV is rebuilt with a simple built-in layout. Only a LaTeX CV keeps your own design. The usual resume
  macros (`\resumeItem`, `\resumeSubheading`, `\cventry`, plain `\item`) are found without any marks in the file.
- After an update that changes how CVs are made, `docker compose exec worker python -m jhp.cv.regenerate` makes the PDFs
  of prepared jobs again without an AI call; add `--tailor` to tailor them again (one call per job).
- When you change the jobs you want (titles, words, places, work modes), the next run checks the stored postings again and
  adds the ones that fit now. To do it at once: `docker compose exec worker python -m jhp.pipeline.refilter`. Jobs already in your
  list stay there, also when a new exclude word matches them.
- When a tailored CV does not pass the checks, the app gives you your base CV instead and says so.
- Your CV, jobs and notes are not encrypted by the app. Turn on disk encryption (BitLocker, FileVault or LUKS).
- One person per installation. There is no phone app and no sync between computers.
- AI answers can be wrong. Read every draft before you use it.

## Run the tests

You need Python 3.12 or newer.

```
python -m pip install -r requirements-dev.txt -r backend/requirements.txt
python -m pytest tests
cd backend
python -m pytest -m "not slow"
cd ..
ruff check backend scripts tests
```

`python -m pytest tests` checks the repository rules. The backend run skips the tests that compile LaTeX. Those are
marked `slow` and need `pdflatex`; run `python -m pytest -m slow` in `backend` if you have it installed.
`python tests/e2e/run_e2e.py` runs the whole product in Docker, with a pretend AI. It costs nothing.

## Contributing

Contributions come through forks and pull requests. Only the maintainer, `404-dev-notFound`,
merges. Read [CONTRIBUTING.md](CONTRIBUTING.md) first, and never commit secrets or personal data.
Everyone taking part is expected to follow the [Code of Conduct](CODE_OF_CONDUCT.md).
Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## Credits

This project contains code from two open-source projects:

- [career-ops](https://github.com/career-ops-hq/career-ops) by Santiago Fernández de Valderrama (MIT)
- [ai-job-search](https://github.com/ai-job-search-dev/ai-job-search) by Mads Lorentzen (MIT)

Thank you to both authors. This project is not affiliated with either. All third-party work is listed in
[NOTICE](NOTICE), with licence texts in [third_party/](third_party/).

## License

[MIT](LICENSE)
