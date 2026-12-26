import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { parse } from "yaml";
import { validateSeedDoc, buildSources, resolveProvider, seedIdOf, buildFolder, serialize, loadSeedFolder } from "../tools/seeds.mjs";
import { validateScanRequest } from "../lib/scan.mjs";
import { providers } from "./helpers/provider-harness.mjs";

const DIR = fileURLToPath(new URL("../../seeds/uae/2026-12-26/", import.meta.url));
const read = (f) => parse(readFileSync(DIR + f, "utf8"));

test("seed: the shipped UAE seed files validate with no errors", () => {
  for (const f of ["uae-employers.yml", "recruiters.yml"]) {
    const { errors } = validateSeedDoc(read(f), f);
    assert.deepEqual(errors, [], f);
  }
});

test("seed: import is idempotent and the committed sources.json is current", async () => {
  const a = await buildFolder(DIR);
  const b = await buildFolder(DIR);
  assert.equal(serialize(a), serialize(b));
  assert.equal(readFileSync(DIR + "sources.json", "utf8"), serialize(a), "run: node tools/seeds.mjs build ../seeds/uae/2026-12-26 > ../seeds/uae/2026-12-26/sources.json");
  assert.equal(a.sources.length, 241);
  assert.equal(a.version, "2026-12-26");
  assert.equal(a.region, "uae");
});

test("seed: every row has a unique stable seed_id, is a seed-scope uae source and carries no personal data", async () => {
  const { sources } = await buildFolder(DIR);
  const ids = sources.map((s) => s.seed_id);
  assert.equal(new Set(ids).size, ids.length);
  for (const s of sources) {
    assert.match(s.seed_id, /^[a-z0-9][a-z0-9-]*$/);
    assert.equal(s.scope, "seed");
    assert.equal(s.region, "uae");
    assert.equal(s.retired, false);
    assert.equal(s.user_modified, false);
    assert.ok(["ats_api", "careers_page", "rss", "json_api"].includes(s.kind));
    assert.ok(s.tier === null || (s.tier >= 0 && s.tier <= 4));
    assert.ok((s.evidence ?? "").length <= 500);
    assert.doesNotMatch(JSON.stringify(s), /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}/);
  }
  assert.ok(sources.filter((s) => s.is_agency).length >= 13, "recruiters are flagged as agencies");
});

test("seed: every enabled row names a shipped provider and builds a valid scan request", async () => {
  const known = await providers();
  const { sources } = await buildFolder(DIR);
  const enabled = sources.filter((s) => s.enabled);
  assert.ok(enabled.length > 100);
  for (const s of enabled) {
    assert.ok(known.has(s.provider), `${s.seed_id}: ${s.provider}`);
    assert.doesNotThrow(() => validateScanRequest({ scan_id: "4f9c2c6e-2d1b-4c7e-9a51-3f0f6f0c1a11", sources: [{ source_id: 1, provider: s.provider, entry: s.config.entry }] }), s.seed_id);
  }
});

test("seed: blocked, unknown and unshipped boards are kept but disabled with a reason", async () => {
  const msgs = [];
  const doc = { companies: [
    { name: "Login Wall Co", ats: "greenhouse", ats_ref: "login-wall", scrape_status: "blocked_login", careers_url: "https://jobs.example.com/" },
    { name: "Mystery Ltd", ats: "unknown", careers_url: "https://mystery.example.com/careers" },
    { name: "Taleo Co", ats: "taleo", ats_ref: "x", careers_url: "https://taleo.example.com/" },
    { name: "Fine Co", ats: "greenhouse", ats_ref: "fine-co", scrape_status: "ok", careers_url: "https://job-boards.greenhouse.io/fine-co" },
  ] };
  const { sources, report } = buildSources(doc.companies, { version: "2026-12-08", region: "uae", log: (m) => msgs.push(m) });
  const by = Object.fromEntries(sources.map((s) => [s.seed_id, s]));
  assert.equal(by["login-wall-co"].enabled, false);
  assert.equal(by["mystery-ltd"].enabled, false);
  assert.equal(by["taleo-co"].enabled, false);
  assert.equal(by["fine-co"].enabled, true);
  assert.deepEqual(by["fine-co"].config.entry, { name: "Fine Co", slug: "fine-co" });
  assert.ok(report.some((r) => r.seed_id === "mystery-ltd" && r.reason === "unknown_ats"));
  assert.deepEqual(msgs, ["unknown ats for mystery-ltd"], "unknown ats is logged");
});

test("seed: validator rejects personal data, bad urls, duplicates and bad shapes", () => {
  const bad = (company) => validateSeedDoc({ companies: [company] }).errors;
  assert.ok(bad({ name: "A", notes: "ask jane.doe@example.com" }).some((e) => /email/.test(e)));
  assert.ok(bad({ name: "A", notes: "call +971 4 123 4567" }).some((e) => /phone/.test(e)));
  assert.ok(bad({ name: "A", evidence: "https://www.linkedin.com/in/someone" }).some((e) => /profile/.test(e)));
  assert.ok(bad({ name: "A", notes: "C:\\Users\\someone\\Desktop\\x" }).some((e) => /machine path/.test(e)));
  assert.ok(bad({ name: "A", careers_url: "http://insecure.example.com" }).length);
  assert.ok(bad({ name: "A", careers_url: "https://u:p@example.com/" }).length);
  assert.ok(bad({ name: "A", tier: 9 }).length);
  assert.ok(bad({ name: "A", scrape_status: "weird" }).length);
  assert.ok(bad({ name: "" }).length);
  assert.ok(validateSeedDoc({ companies: [{ name: "Same Co" }, { name: "same co" }] }).errors.some((e) => /duplicate/.test(e)));
  assert.ok(validateSeedDoc({ companies: [] }).errors.length);
  assert.ok(validateSeedDoc(null).errors.length);
});

test("seed: provider resolution per ATS family", () => {
  assert.deepEqual(resolveProvider({ ats: "ashby", ats_ref: "lean-tech (jobs.ashbyhq.com/lean-tech)" }), { provider: "ashby", entry: { slug: "lean-tech" } });
  assert.equal(resolveProvider({ ats: "workday", ats_ref: "acme.wd3.myworkdayjobs.com/External" }).entry.careers_url, "https://acme.wd3.myworkdayjobs.com/External");
  assert.ok(resolveProvider({ ats: "workday", ats_ref: "acme.wd3.myworkdayjobs.com/External" }).entry.workday_locations.includes("United Arab Emirates"));
  assert.equal(resolveProvider({ ats: "oracle_hcm", ats_ref: "acme.fa.us2/CX_1" }).entry.careers_url, "https://acme.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1");
  assert.equal(resolveProvider({ ats: "custom", ats_ref: "phenom: ats", careers_url: "https://careers.example.com/ae/en" }).provider, "phenom");
  assert.equal(resolveProvider({ ats: "greenhouse", ats_ref: "../etc" }).reason, "bad_slug");
  assert.equal(resolveProvider({ ats: "comeet", ats_ref: "x" }).reason, "no_provider_for_comeet");
  assert.equal(seedIdOf("Müller & Söhne (UAE)"), "muller-and-sohne-uae");
});

test("seed: the folder loader reports validation errors instead of importing bad data", async () => {
  const { loadSeedFolder: load } = await import("../tools/seeds.mjs");
  const { companies, errors } = await load(DIR);
  assert.deepEqual(errors, []);
  assert.equal(companies.length, 241);
  assert.ok(typeof loadSeedFolder === "function");
});

test("seed: every source says why it is not scanned, or is scanned; none claims a status it never had", async () => {
  const { sources } = await buildFolder(DIR);
  for (const s of sources) {
    assert.equal(s.status_reason === null, s.enabled, s.seed_id);
    if (!s.enabled) assert.equal(s.scrape_status, null, s.seed_id);
  }
  assert.ok(sources.filter((s) => s.enabled).length >= 160);
});

test("seed: a recipe's own listing page wins over the page people use, and its disabled_reason keeps the source off", () => {
  const base = { ats: "custom", careers_url: "https://jobs.example.com/all?c=1" };
  const recipe = { provider: "html-list", careers_url: "https://jobs.example.com/uae", item: "li" };
  const { sources } = buildSources([
    { ...base, name: "Works", scan_config: recipe },
    { ...base, name: "Token", scrape_status: "js_only", scan_config: { ...recipe, disabled_reason: "js_only_token: x" } },
    { ...base, name: "Robots", scan_config: { ...recipe, disabled_reason: "robots_disallow: x" } },
  ], { version: "2026-12-26", region: "uae" });
  const [works, token, robots] = sources;
  assert.deepEqual(works.config.entry, { name: "Works", careers_url: "https://jobs.example.com/uae", html_list: { item: "li" } });
  assert.deepEqual([works.enabled, works.status_reason], [true, null]);
  assert.deepEqual([token.enabled, token.status_reason], [false, "js_rendered"]);
  assert.deepEqual([robots.enabled, robots.status_reason], [false, "robots_disallowed"]);
});

test("seed: status_reason switches a source off, a wrong one is refused, the others follow from the research", () => {
  const board = { ats: "greenhouse", ats_ref: "acme", careers_url: "https://jobs.example.com/" };
  const reasonOf = (c) => buildSources([{ name: "Acme", ...c }], { version: "2026-12-26", region: "uae" }).sources[0].status_reason;
  assert.equal(reasonOf({ ...board, status_reason: "page_gone" }), "page_gone");
  assert.equal(reasonOf({ ...board, scrape_status: "blocked_login" }), "login_required");
  assert.equal(reasonOf({ ...board, scrape_status: "blocked_captcha" }), "bot_protection");
  assert.equal(reasonOf({ ats: "unknown", scrape_status: "js_only" }), "js_rendered");
  assert.equal(reasonOf({ ats: "unknown" }), "no_adapter");
  assert.equal(reasonOf(board), null);
  assert.match(validateSeedDoc({ companies: [{ name: "Acme", status_reason: "because" }] }).errors.join(), /status_reason/);
});

test("seed: a Teamtailor site on its own domain is read there; a slug can be given next to another ats", () => {
  assert.deepEqual(resolveProvider({ ats: "teamtailor", ats_ref: "careers.example.com" }), { provider: "teamtailor", entry: { careers_url: "https://careers.example.com/" } });
  assert.deepEqual(resolveProvider({ ats: "custom", scan: { provider: "smartrecruiters", slug: "Acme" } }), { provider: "smartrecruiters", entry: { slug: "Acme" } });
});
