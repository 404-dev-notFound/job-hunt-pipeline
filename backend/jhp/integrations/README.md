# jhp.integrations (WP9)

Sources T0 and T1, the ingest API for the browser extension and contrib tools, and the optional Apollo client.

| Tier | What | Module |
|---|---|---|
| T0 | paste text / URL, `.eml` and CSV import | `paste`, `csv_import`, `eml`, `services` |
| T1 | Google Alerts RSS (default), alert e-mails (templates are data in `config/alert_templates.json`), Gmail read-only OAuth with your own Google Cloud project | `alerts_rss`, `email_alerts`, `gmail_oauth` (API side), `gmail` (worker side) |
| T2-T4 | click-to-save extension and contrib tools post to `/api/ingest/v1/*` with an app-issued token | `ingest_api`, `tokens`, `walls` |
| optional | Apollo: free search, one confirmed reveal per contact, credit caps | `apollo`, `config/apollo_limits.json` |

Rules: everything a source produces lands in `inbox` as a `NormalizedPosting`; every byte from mail, feeds, pages and
requests is untrusted data; the API process makes no outbound call (`scripts/check_egress.py`), all network work is in
`jhp.worker.handlers.integrations` through `safe_http.SafeFetcher` (public IPs only, pinned, capped, no blind redirects).

Gmail sync position (`gmail_cursor`, stored in the internal row `gmail_state`): a poll reads at most 100 messages and
lists at most 5 pages; the next poll continues where it stopped. A temporary failure (429, 5xx, network) delays a
message, never drops it; a message that keeps failing while others can be read is given up after 5 tries.

Apollo credits: a reveal reserves one credit and one contact slot first. A refused or unsent request gives both back; a
request that went out without a usable answer keeps the credit counted (Apollo may have charged) and frees the slot.

Run the tests (from `backend/`): `python -m pytest tests/integrations -q -p no:cacheprovider`.
