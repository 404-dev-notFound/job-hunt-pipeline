# linkedin-guest (T3): read this first

**This tool breaks LinkedIn's Terms of Service.** LinkedIn's user agreement (section 8.2) forbids scraping and "bots or
other unauthorized automated methods", and its robots.txt disallows `/jobs-guest/`. This tool requests exactly those
public guest pages from your own computer, without logging in. The realistic consequence is that LinkedIn throttles or
blocks your IP address; LinkedIn does not publish its thresholds, so nobody can tell you how many requests are "safe".
You run it on your own responsibility. It is off by default and does nothing unless you pass `--i-accept-the-risk`.

## What it does

1. Asks LinkedIn's public guest search for each query (at most 5 queries, 3 pages each) and opens at most 20 job pages
   per run, 8 to 15 seconds apart (random), at most 2 runs per 24 hours.
2. Posts each open posting to your own app (`http://127.0.0.1:8765`) with a contrib ingest token.

## What it never does

- Log in, send cookies, type passwords or solve CAPTCHAs. The user agent says what it is.
- Retry a refusal. The first 429, 999, 401, 403, redirect to an auth wall, CAPTCHA or "verify you are human" page ends
  the run and is reported to your app. Three walls within 24 hours pause the tool for good: it stays paused (also after 24 hours) until you delete its
  state file (`~/.jhp-linkedin-guest-state.json`, timestamps and one flag only). An unreadable state file also stops it. A server error (5xx) gets exactly one retry.
- Follow redirects or request anything outside `https://www.linkedin.com/jobs-guest/jobs/api/`.
- Apply, message or connect.

## Use

```
JHP_INGEST_TOKEN=jhp_it_...  node src/cli.js --location "Dubai" --query "ml engineer" --i-accept-the-risk
```

Do not route the tool through a proxy: if you set `NODE_USE_ENV_PROXY=1` with `HTTP_PROXY`, also set
`NO_PROXY=127.0.0.1,localhost`, otherwise the ingest token would travel through the proxy (the tool refuses to start).

In the app: switch tier T3 on (Settings, Sources) and create an ingest token with client "contrib". Node 22 or newer,
no dependencies. Tests: `npm test`.

Derived in part from ai-job-search (c) Mads Lorentzen, MIT: the parsing of the guest HTML in `src/parse.js`
(see `third_party/ai-job-search/LICENSE`). Fetching, pacing, stop rules and posting are new.
