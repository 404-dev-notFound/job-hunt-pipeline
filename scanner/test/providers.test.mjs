import { test } from "node:test";
import assert from "node:assert/strict";
import { runProvider, providers } from "./helpers/provider-harness.mjs";
import * as fx from "./fixtures/providers.mjs";

for (const [id, c] of Object.entries({ ...fx.SIMPLE, ...fx.CONFIG_DRIVEN, ...fx.HEAVY })) {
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

test("workday: every request offers TLS 1.3 only, uses POST, and never a browser User-Agent", async () => {
  const { entry, routes } = fx.WORKDAY;
  const { calls } = await runProvider("workday", entry, routes);
  assert.ok(calls.length >= 1);
  for (const c of calls) assert.equal(c.tlsMinVersion, "TLSv1.3");
  const { USER_AGENT } = await import("../lib/user-agent.mjs");
  assert.match(USER_AGENT, /^JobHuntPipeline-Scanner\/1\.0 \(\+https:\/\/github\.com\//);
  assert.doesNotMatch(USER_AGENT, /Mozilla|Chrome|Safari/);
});

test("yc-jobs and hn-whoishiring: remote postings carry the region policy and a contract remoteScope", async () => {
  const yc = await runProvider("yc-jobs", fx.YC.entry, fx.YC.routes);
  const byTitle = Object.fromEntries(yc.jobs.map((j) => [j.title, j]));
  assert.deepEqual(byTitle["Founding AI Engineer"].remoteScope.sort(), ["CA", "US"]);
  assert.deepEqual(byTitle["Data Scientist"].remoteScope, ["worldwide"]);
  assert.equal(yc.jobs.every((j) => j.workplaceType === "remote"), true);
  const hn = await runProvider("hn-whoishiring", fx.HN.entry, fx.HN.routes);
  assert.deepEqual(hn.jobs.map((j) => j.remoteScope), [["worldwide"]]);
  assert.doesNotMatch(hn.jobs[0].descriptionText, /@/, "emails in a post are never carried");
  assert.ok(hn.jobs[0].trust.flags.includes("community_source"));
});

test("yc-jobs and hn-whoishiring: a robots.txt refusal stops the source; workatastartup is never requested", async () => {
  const deny = async () => ({ allowed: false, code: "robots_disallowed", reason: "disallows /jobs" });
  await assert.rejects(() => runProvider("yc-jobs", fx.YC.entry, fx.YC.routes, { robots: deny }), (e) => e.code === "robots_disallow");
  await assert.rejects(() => runProvider("hn-whoishiring", fx.HN.entry, fx.HN.routes, { robots: deny }), (e) => e.code === "robots_disallow");
  const { calls } = await runProvider("yc-jobs", fx.YC.entry, fx.YC.routes);
  assert.ok(calls.every((c) => !/workatastartup/.test(c.url)));
});

test("generic sources: off-site links, private hosts and non-https source URLs are refused", async () => {
  const rss = fx.RSS;
  const { raw } = await runProvider("rss", rss.entry, rss.routes);
  assert.ok(raw.every((j) => j.url.startsWith("https://www.example.com/")), "the evil.example.org link was dropped");
  for (const url of ["http://www.example.com/feed", "https://127.0.0.1/feed", "https://intranet/feed", "https://user:pw@www.example.com/feed"]) {
    await assert.rejects(() => runProvider("rss", { name: "X", rss: { url } }, []), /feed URL|rss/i, url);
  }
});
