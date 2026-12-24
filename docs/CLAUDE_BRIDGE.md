# Claude bridge (experimental, off by default)

## What it is

A small program you start on your own computer. It lets the app use the `claude` command-line tool that you already
logged in to with your Claude subscription. The app sends a prompt to the bridge. The bridge runs `claude -p` and sends
the answer back. You need no API key.

It is **experimental**. It is **off by default**. Nothing starts it for you. If you never start it, nothing changes.

## Anthropic's written confirmation

> **PLACEHOLDER. There is no confirmation here yet.**
> Anthropic's written confirmation: (owner to add link/quote, and whether it also covers other people who run this app)

Until that line is filled in, treat the question as open. Anthropic's terms say apps should use API keys, and that
Anthropic may enforce them without notice. Using this bridge is your own choice and your own risk. Your account could
be limited. If you want no risk, use an API key (Anthropic, Gemini) or a local model instead.

## What you need

- Node.js 22 or newer.
- The `claude` command, version 2.1.357 or newer (the flags below were checked on 2.1.357). Install it from Anthropic.
- A Claude subscription that works with `claude` (run `claude` once, log in).

## Start it

1. Log in once. In a terminal on your computer run `claude` and log in the way it asks. Quit it.
2. Start the bridge. From the project folder:

   ```
   node contrib/claude-bridge/src/cli.js
   ```

3. It prints an address and a token, once. Keep the window open. Copy the token.
4. Start the app with the extra file:

   ```
   docker compose -f compose.yaml -f compose.claude-bridge.yml up
   ```

5. In the app, open Settings, AI provider. Choose **Claude subscription (experimental bridge)**. Paste the token. Press
   **Test connection**. It checks that the bridge is reachable, the token is right and `claude` is logged in. It does not
   use your quota.

The bridge listens on port 47821 by default. Use `--port <n>` to change it (then set `JHP_CLAUDE_BRIDGE_URL`), or
`--port 0` for a random port. A new token is made every time you start the bridge, so paste it again after a restart.

On Linux with plain Docker (not Docker Desktop), a service on 127.0.0.1 is not reachable from a container. Start the
bridge with `--bind <docker bridge address>` (a private address such as 172.17.0.1). The token is still needed.

## How it protects you

- **Loopback only.** It listens on 127.0.0.1 (or the private address you choose). It refuses a public address.
- **One token.** Every request needs it. It is random, shown once and never saved. It is compared in constant time.
- **No browser access.** It refuses any request that has an `Origin` header, and any Host name that is not loopback or
  `host.docker.internal` on its own port. A web page cannot talk to it.
- **No tools.** `claude` runs with `--tools ""`, `--disallowedTools mcp__*`, `--permission-prompts none` and
  `--max-turns` 1 or 2. It cannot read files, run commands or browse. Job-posting text cannot make it do anything.
- **Nothing extra loads.** `--safe-mode`, `--setting-sources ""`, `--strict-mcp-config` and `--disable-slash-commands` switch off your plugins,
  hooks, skills, rules, CLAUDE.md, memory and MCP servers, and they stop an `env` block in your own
  `~/.claude/settings.json` (for example an `ANTHROPIC_API_KEY`) from changing how `claude` is billed. Without them, one call on the maintainer's machine ran 52
  hooks and loaded 476 tools. With them: 0 and 0. See `contrib/claude-bridge/scripts/prove-isolation.mjs`.
- **Empty folder.** Each call runs in a new empty temporary folder that is deleted afterwards.
- **Scrubbed environment.** The child gets only PATH, your home folder, a few Windows variables and fixed switches. It
  never gets `ANTHROPIC_API_KEY` (that would bill the API, not your plan), proxies, base-URL overrides or other keys.
- **No logs of content.** The bridge logs only the time, the path, the status and how long it took.
- **Limits.** 256 KB per request, one request at a time, 4 waiting, a time limit per call (default 180 s) and a cap on
  the size of the answer. A call that runs too long is killed with everything it started. The bridge gives up a few seconds
  before the app does, and if the app hangs up the bridge kills the running `claude` and drops queued work.
- **No login handling.** The bridge never reads or copies your Claude login. `claude` keeps it.
- **No dollars counted.** The app counts every call attempt (200 a day), including failed and timed-out ones and the
  one repair call, and tokens when `claude` reports them. It never retries a call by itself: one app call starts at
  most one `claude` run (plus one counted repair call when the answer is unusable). The dollar figure `claude` reports is shown for
  information only and is never counted against your money limits.

## What it does NOT protect

- Anyone who can run programs as you on this computer can read your Claude login anyway, and can talk to the bridge if
  they get the token.
- If you pass a public address to `--bind` you are on your own.
- Your prompts, including your CV text and job postings, go to Anthropic, as with any Claude use.
- It cannot stop Anthropic from applying its terms to your account.
- On a machine with managed (organisation) Claude settings, the managed hooks of force-enabled plugins can still run in
  safe mode. Check `/status` in `claude`.
- The error messages from `claude` are matched by text (limit, not logged in). A new wording from Anthropic can show up
  as a generic error until the matcher is updated.

## Limits you will notice

- Your plan's usage limits apply (the five-hour window and the weekly limit). Bulk scoring uses the same pool as your
  chat and coding. When it is used up, calls stop with "usage limit reached" and are not counted as failures.
- Calls are slower than the API (a second or two for a short one) and run one at a time.
- Every call starts a fresh `claude` process.
- On Windows, a `claude` that was installed with npm does not work with the bridge. It installs a `.cmd` file, and the
  bridge starts only real programs. Use Anthropic's own installer.

## Remove it

1. Press Ctrl+C in the bridge window.
2. Start the app without the second file: `docker compose up`.
3. In Settings, choose another provider. Delete the token under the same screen.

Nothing else was installed or saved.

## For developers

- Bridge tests (fake `claude`, no quota): `cd contrib/claude-bridge && npm test`.
- One real call to check the flags (uses a few hundred tokens): `JHP_CLAUDE_CLI_SMOKE=1 npm test`.
- Isolation proof with canary files and a host log: `node scripts/prove-isolation.mjs --canary`.
- Request: `POST /v1/complete` with `{system?, user, json_schema?, max_output_tokens?, model_tier}`. Answer:
  `{ok, text | structured, usage, notional_cost_usd}` or `{ok:false, error_kind, message}` where `error_kind` is
  `rate_limited`, `not_logged_in`, `timeout`, `bad_output`, `bridge_error` or `busy`. `GET /v1/status` answers
  `{logged_in, plan}`.
- Backend side: `backend/jhp/llm/providers/claude_cli.py`. The secret is named `claude_bridge_token`; the address is
  `JHP_CLAUDE_BRIDGE_URL` (loopback, `host.docker.internal` or `host-gateway` only).
