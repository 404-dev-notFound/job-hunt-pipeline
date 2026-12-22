import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { normalizeUrl, canonicalJobKey, postingLanguageKey, isAggregatorUrl, aggregatorPostingId } from "../vendor/lib/url-key.mjs";

// The 200-URL golden file is shared with the Python port (backend/jhp/domain/url_key.py, WP3). It is copied from
// backend/tests/domain/fixtures/url_key_golden.json; both implementations must reproduce every row.
const GOLDEN = JSON.parse(readFileSync(fileURLToPath(new URL("./fixtures/url_key_golden.json", import.meta.url)), "utf8"));

test("url-key: the golden file has 200 rows", () => {
  assert.equal(GOLDEN.length, 200);
});

for (const [i, row] of GOLDEN.entries()) {
  test(`url-key golden #${i}`, () => {
    assert.equal(normalizeUrl(row.url), row.normalize, row.url);
    assert.equal(canonicalJobKey(row.url) ?? "", row.canonical ?? "", row.url);
    const lang = postingLanguageKey(row.url);
    const [key, language] = Array.isArray(lang) ? lang : [lang?.key, lang?.language];
    assert.deepEqual([key ?? "", language ?? ""], [row.language_key ?? "", row.language ?? ""], row.url);
    assert.equal(isAggregatorUrl(row.url), row.aggregator, row.url);
    const agg = aggregatorPostingId(row.url);
    assert.deepEqual(agg ? [...(Array.isArray(agg) ? agg : [agg.domain, agg.id])] : null, row.aggregator_id, row.url);
  });
}
