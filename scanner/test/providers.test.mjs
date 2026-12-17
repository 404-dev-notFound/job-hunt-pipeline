import { test } from "node:test";
import assert from "node:assert/strict";
import { runProvider, providers } from "./helpers/provider-harness.mjs";
import * as fx from "./fixtures/providers.mjs";

for (const [id, c] of Object.entries({ ...fx.SIMPLE, ...fx.CONFIG_DRIVEN })) {
  test(`provider ${id}: saved fixture maps to contract-valid jobs`, async () => {
    const { jobs, calls } = await runProvider(id, c.entry, c.routes);
    assert.equal(jobs.length, c.expect.count, JSON.stringify(calls));
    const first = jobs[0];
    for (const [k, v] of Object.entries(c.expect.first)) {
      if (k === "listing") assert.deepEqual([first.listingIdentity?.ats_provider, first.listingIdentity?.board_slug, first.listingIdentity?.posting_id], v);
      else assert.equal(first[k], v, k);
    }
    for (const call of calls) assert.ok(call.url.startsWith("https://"), call.url);
  });
}

test("every provider the scanner ships is loaded and none scrapes workatastartup", async () => {
  const ids = [...(await providers()).keys()];
  for (const id of ["greenhouse", "lever", "ashby", "workable", "smartrecruiters", "teamtailor", "recruitee", "pinpoint", "oraclecloud", "successfactors", "workday",
    "phenom", "avature", "eightfold", "radancy", "amazon", "google", "rss", "json-api", "html-list", "hn-whoishiring", "yc-jobs"]) assert.ok(ids.includes(id), id);
  assert.equal(ids.some((id) => /workatastartup/i.test(id)), false);
});
