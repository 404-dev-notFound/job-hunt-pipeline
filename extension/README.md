# Click-to-save extension (T2, off by default)

A Manifest V3 extension for Chromium browsers. You open a job page, click the toolbar button, and the extension reads
what is visible on that one page and sends it to YOUR app at `http://127.0.0.1:8765`. Nothing else happens.

## Read this first: site terms and account risk

LinkedIn, Indeed and Wellfound forbid scraping and automated copying in their terms, and LinkedIn's help pages name
browser extensions that copy page content. A click-to-save extension that copies the page you are reading is much
weaker than a crawler, but a literal reading of those terms still covers it, and the sites decide how to enforce them.
Using it can lead to a warning or restriction of your account. hiring.cafe's terms could not be verified. You accept
that risk yourself; the tier is off until you switch it on in the app (Settings, Sources, T2) after reading this.

## What it does and does not do

- Runs only when you click. No background page, no always-on content script, no remote code.
- Permissions are exactly `activeTab`, `scripting` and `storage`; host access is only `http://127.0.0.1:8765/*`.
- Reads title, company, location and the visible description (JSON-LD `JobPosting` first, then the site adapter's
  selectors in `src/adapters.js`, then Open Graph). The text is plain: tags and scripts never leave the page.
- Never signs in, types, clicks, solves CAPTCHAs or applies. If the page is a login, CAPTCHA, "verify you are human" or
  block page (rules in `src/walls.js`) it reads nothing, saves nothing and reports the wall to your app.
- Cookies are never read. The only secret is the app-issued token in `chrome.storage.local`.

The selectors are best-effort descriptions of public page markup and are not verified against the live sites; the saved
fictional pages in `tests/fixtures` prove the mechanism only. When a site changes, edit `src/adapters.js`.

## Install (developer mode, "Load unpacked")

1. In the app: Settings, Sources, switch T2 on, create an ingest token for "Chrome extension" (shown once).
2. Run `node tools/pack.mjs` in this folder: it writes `build/` (the shipped files plus the manifest with the public key
   from `public-key.pem` injected, so the extension id is the same everywhere).
3. Chrome: `chrome://extensions`, Developer mode, Load unpacked, pick `extension/build`. The id is
   `hogeicidbjdfgomkbbgefmkfeedfdpdn` (`node tools/extension-id.mjs`). Set `JHP_EXTENSION_ID` to it for the app (the api accepts requests from
   `chrome-extension://<id>` only).
4. Open the popup, paste the token, click "Store token".

## Tests

`cd extension && npm ci --ignore-scripts && npm run lint && npm test` (Node 22+). `linkedom` (ISC, dev only) provides a
DOM for the saved fictional pages. The golden request bodies in `tests/golden` are validated against the server's schema
by `backend/tests/integrations/test_extension_contract.py`.
