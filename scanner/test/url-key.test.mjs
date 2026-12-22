import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { normalizeUrl, canonicalJobKey, postingLanguageKey, isAggregatorUrl, aggregatorPostingId } from "../vendor/lib/url-key.mjs";

// The 200-URL golden file is shared with the Python port (backend/jhp/domain/url_key.py, WP3). It is copied from
// backend/tests/domain/fixtures/url_key_golden.json; both implementations must reproduce every row.
const GOLDEN = JSON.parse(readFileSync(fileURLToPath(new URL("./fixtures/url_key_golden.json", import.meta.url)), "utf8"));

// Known differences between this Node copy and the Python port (backend/jhp/domain/url_key.py); none is covered by the
// golden rows and none may be "fixed" by editing them:
//  - userinfo: the Python port strips `user:pw@` from every key; the WHATWG URL used here keeps it until the caller
//    refuses the URL (the contract's HttpsUrl and this scanner's transport both reject credentials anyway);
//  - numeric IPv4 shorthand such as `0x7f.1` or `2130706433`: URL parsing folds them to dotted quads, Python does not;
//  - percent-encoded host labels: URL parsing decodes and IDNA-maps them, Python's urlsplit does not.
// All three only concern hosts the scanner never fetches (IP literals, credentials) so no scanned posting is affected.
//
// Host scoping (scanner patch, new in this copy): `gh_jid` on a host that is not a Greenhouse board is a claim by that
// site, not proof of a Greenhouse posting, so its key is `greenhouse:<host>:<id>`. test/fixtures/url_key_golden_hostscope.json
// holds the hostile and legitimate cases; row 15 of the shared 200-URL file predates scoping and is overridden by it.
const SCOPED = JSON.parse(readFileSync(fileURLToPath(new URL("./fixtures/url_key_golden_hostscope.json", import.meta.url)), "utf8"));
const scopedByUrl = new Map(SCOPED.map((r) => [r.url, r.canonical]));

test("url-key: the golden file has 200 rows", () => {
  assert.equal(GOLDEN.length, 200);
});

for (const [i, row] of GOLDEN.entries()) {
  test(`url-key golden #${i}`, () => {
    assert.equal(normalizeUrl(row.url), row.normalize, row.url);
    assert.equal(canonicalJobKey(row.url) ?? "", scopedByUrl.get(row.url) ?? row.canonical ?? "", row.url);
    const lang = postingLanguageKey(row.url);
    const [key, language] = Array.isArray(lang) ? lang : [lang?.key, lang?.language];
    assert.deepEqual([key ?? "", language ?? ""], [row.language_key ?? "", row.language ?? ""], row.url);
    assert.equal(isAggregatorUrl(row.url), row.aggregator, row.url);
    const agg = aggregatorPostingId(row.url);
    assert.deepEqual(agg ? [...(Array.isArray(agg) ? agg : [agg.domain, agg.id])] : null, row.aggregator_id, row.url);
  });
}

for (const [i, row] of SCOPED.entries()) {
  test(`url-key host scope #${i}: ${row.why}`, () => {
    assert.equal(canonicalJobKey(row.url), row.canonical, row.url);
  });
}

test("url-key host scope: only the shared row 15 differs from the shared golden file", () => {
  const differing = GOLDEN.filter((row) => scopedByUrl.has(row.url) && scopedByUrl.get(row.url) !== row.canonical);
  assert.deepEqual(differing.map((r) => r.url), ["https://careers.example.com/open?gh_jid=4012345&utm_source=x"]);
});
