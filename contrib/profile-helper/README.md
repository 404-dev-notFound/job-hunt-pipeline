# profile-helper (T4): design notes only, nothing is shipped

**Not implemented.** This folder only records the intended design so that nobody builds a riskier version by accident.

A T4 helper would drive a dedicated Chrome profile (its own `--user-data-dir`) in which YOU have logged in by hand,
and read the result pages of saved searches at 10 to 20 seconds per page load (25 loads per source per run, one run per
6 hours), posting through the same ingest API as the extension. That combines your real account with automation, which
LinkedIn, Indeed and Wellfound forbid: **the consequence can be a restricted or closed account**, not just a blocked IP.

Hard rules for any implementation: never type into a login form, never solve a CAPTCHA, stop at the first wall, no
retries, no cookie or credential handling or storage by this project (the browser profile keeps its own session on your
disk), no stealth patches, no proxy rotation, prepare only. Because of the account risk this tier is not shipped; the
click-to-save extension (T2) covers logged-in pages one click at a time.
