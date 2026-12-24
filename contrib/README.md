# contrib/: optional tools that break site terms. OFF by default.

Nothing in this folder is imported, built or run by the app. Each tool is a separate command-line program that you
start yourself, after reading its README, and each one tells you in plain words which site's terms it conflicts with
and what can happen to you. You accept that risk yourself; nobody, including the authors, can predict whether or how a
site enforces its terms.

| Tool | What it does | Risk |
|---|---|---|
| `linkedin-guest/` (T3) | reads LinkedIn's public guest job pages slowly, without logging in, and posts them to your app | LinkedIn forbids automated access; your IP may be throttled or blocked |
| `claude-bridge/` | lets the app use your own logged-in `claude` CLI through a loopback bridge (no API key): EXPERIMENTAL | Anthropic may treat automated use of a subscription as against its terms; your plan limits apply. See `docs/CLAUDE_BRIDGE.md` |
| `profile-helper/` (T4) | design notes only, nothing shipped | would use a logged-in browser profile: account restriction risk |

Common rules: pacing of 8 to 15 seconds between requests, stop at the first wall (login, CAPTCHA, "verify you are
human", block) without retrying, no passwords typed, no CAPTCHAs solved, no cookies or credentials stored by this
project, prepare only (nothing is applied, sent or connected). Posting to your app needs a contrib-scoped ingest token
and the matching tier switched on in the app; both are off by default.
