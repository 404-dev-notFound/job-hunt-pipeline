// Seed validator and importer for seeds/<region>/<version>/*.yml.
//
// `validateSeedFile` checks a parsed seed document, `buildSources` turns validated companies into rows
// shaped like the `sources` table (contract Source model, minus id), and the CLI writes them as JSON.
// Dev tool only: it needs the `yaml` devDependency and is not shipped in the scanner image.
//
//   node tools/seeds.mjs validate ../seeds/uae/2026-12-26/uae-employers.yml ../seeds/uae/2026-12-26/recruiters.yml
//   node tools/seeds.mjs build ../seeds/uae/2026-12-26 > ../seeds/uae/2026-12-26/sources.json
//   node tools/seeds.mjs check ../seeds/uae/2026-12-26      (fails when sources.json is stale)
//
// Rules: public employer data only (no emails, phone numbers or personal profile links), https URLs,
// every row has a stable `seed_id` (slug of the name), unknown or unreadable boards are kept but
// disabled with a reason, so nothing the research found is lost and nothing risky runs by default.

import { readFileSync, readdirSync, existsSync } from "node:fs";
import { basename, join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const ATS_SLUG_PROVIDERS = new Set(["greenhouse", "lever", "ashby", "workable", "smartrecruiters", "recruitee", "teamtailor", "pinpoint"]);
const SHIPPED_PROVIDERS = new Set([...ATS_SLUG_PROVIDERS, "workday", "oraclecloud", "successfactors", "phenom", "avature", "eightfold", "radancy", "amazon", "google", "rss", "json-api", "html-list"]);
const BLOCKED_STATUSES = new Set(["blocked_login", "blocked_captcha", "forbidden"]);
const SCRAPE_STATUS = { ok: "reachable", js_only: null, empty: "empty", blocked_captcha: "blocked", blocked_login: "blocked", forbidden: "blocked" };
const SCAN_CONFIG_KEYS = { "html-list": "html_list", "json-api": "json_api", rss: "rss" };
const SCAN_ONLY_KEYS = new Set(["provider", "slug", "public_api", "location_scoped", "disabled_reason"]);
/** Why a source is not scanned: the codes a seed entry may carry in `status_reason` (contract SourceReason). An entry with one is off. */
const STATUS_REASONS = new Set(["robots_disallowed", "js_rendered", "bot_protection", "login_required", "site_unreachable", "page_gone", "no_job_list", "no_adapter", "no_local_openings", "board_too_large", "stale_listings"]);
const BLOCKED_REASON = { blocked_login: "login_required", blocked_captcha: "bot_protection", forbidden: "bot_protection" };
const VENDOR_PATTERNS = [["phenom", /phenom/i], ["avature", /avature/i], ["eightfold", /eightfold/i], ["radancy", /radancy|talentbrew/i]];
const WORKDAY_LOCATIONS = ["United Arab Emirates", "UAE", "Dubai", "Abu Dhabi"];
const SLUG = /^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/;
const FORBIDDEN_KEYS = new Set(["__proto__", "prototype", "constructor"]);
const PII_PATTERNS = [
  [/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/, "email address"],
  [/\+\d[\d\s().-]{8,}\d/, "phone number"],
  [/linkedin\.com\/(?:in|pub)\//i, "personal profile link"],
  [/[A-Za-z]:\\(?:Users|Documents|Desktop)\\|(?:^|\s)\/(?:Users|home)\/[^/\s]+\/(?:Desktop|Documents|\.)/, "machine path"],
];

const str = (v) => (typeof v === "string" ? v.trim() : "");

/** Stable slug of a company name. */
export function seedIdOf(name) {
  return str(name).normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/&/g, " and ").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 120);
}

function httpsUrl(raw) {
  try {
    const u = new URL(str(raw));
    return u.protocol === "https:" && !u.username && !u.password ? u : null;
  } catch {
    return null;
  }
}

function scanForPii(value, path, out) {
  if (typeof value === "string") {
    for (const [re, label] of PII_PATTERNS) if (re.test(value)) out.push(`${path}: contains a ${label}`);
  } else if (Array.isArray(value)) {
    value.forEach((v, i) => scanForPii(v, `${path}[${i}]`, out));
  } else if (value && typeof value === "object") {
    for (const [k, v] of Object.entries(value)) {
      if (FORBIDDEN_KEYS.has(k)) out.push(`${path}: forbidden key ${k}`);
      scanForPii(v, `${path}.${k}`, out);
    }
  }
}

/**
 * @param {any} doc parsed YAML
 * @returns {{ errors: string[], warnings: string[] }}
 */
export function validateSeedDoc(doc, file = "seed") {
  const errors = [];
  const warnings = [];
  const fail = (m) => errors.push(`${file}: ${m}`);
  if (!doc || typeof doc !== "object" || Array.isArray(doc)) return { errors: [`${file}: not a mapping`], warnings };
  if (!Array.isArray(doc.companies) || doc.companies.length === 0) fail("`companies` must be a non-empty list");
  const seen = new Map();
  (doc.companies ?? []).forEach((c, i) => {
    const at = `companies[${i}]`;
    if (!c || typeof c !== "object" || Array.isArray(c)) return fail(`${at} must be a mapping`);
    const name = str(c.name);
    if (!name || name.length > 200) fail(`${at}.name is required (max 200 chars)`);
    const id = seedIdOf(name);
    if (!id) fail(`${at}.name has no usable characters`);
    if (seen.has(id)) fail(`${at}: duplicate seed id "${id}" (also companies[${seen.get(id)}])`);
    seen.set(id, i);
    if (c.tier !== undefined && !(Number.isInteger(c.tier) && c.tier >= 0 && c.tier <= 4)) fail(`${at}.tier must be an integer 0-4`);
    if (c.careers_url !== undefined && !httpsUrl(c.careers_url)) fail(`${at}.careers_url must be an https URL without credentials`);
    if (c.verified_on !== undefined && !/^\d{4}-\d{2}-\d{2}$/.test(String(c.verified_on))) fail(`${at}.verified_on must be YYYY-MM-DD`);
    if (c.scrape_status !== undefined && !(c.scrape_status in SCRAPE_STATUS)) fail(`${at}.scrape_status "${c.scrape_status}" is not known`);
    if (c.scan_config !== undefined && (typeof c.scan_config !== "object" || c.scan_config === null || Array.isArray(c.scan_config) || typeof c.scan_config.provider !== "string")) fail(`${at}.scan_config needs a provider id`);
    if (c.scan !== undefined && (typeof c.scan !== "object" || Array.isArray(c.scan) || c.scan === null)) fail(`${at}.scan must be a mapping`);
    if (c.status_reason !== undefined && !STATUS_REASONS.has(c.status_reason)) fail(`${at}.status_reason "${c.status_reason}" is not known`);
    if (c.scan?.api !== undefined && !httpsUrl(c.scan.api)) fail(`${at}.scan.api must be an https URL`);
    if (c.scan?.careers_url !== undefined && !httpsUrl(c.scan.careers_url)) fail(`${at}.scan.careers_url must be an https URL`);
    const pii = [];
    scanForPii(c, at, pii);
    for (const p of pii) fail(p);
  });
  const pii = [];
  scanForPii(doc.unreachable ?? [], "unreachable", pii);
  for (const p of pii) fail(p);
  if (doc.verified_on !== undefined && !/^\d{4}-\d{2}-\d{2}$/.test(String(doc.verified_on))) fail("verified_on must be YYYY-MM-DD");
  return { errors, warnings };
}

function workdayApi(ref) {
  const r = str(ref).split(/\s/)[0];
  const m = r.match(/^([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com\/([^/?#]+)/i) || r.match(/^([a-z0-9-]+)\/(wd\d+)\/([^/?#]+)/i) || r.match(/^([a-z0-9-]+)\.(wd\d+)\/([^/?#]+)/i);
  return m ? `https://${m[1]}.${m[2]}.myworkdayjobs.com/${m[3]}` : null;
}

function oracleSite(ref) {
  const m = str(ref).split(/\s/)[0].match(/^([a-z0-9.-]+)\/([A-Za-z0-9_]+)$/);
  if (!m) return null;
  let host = m[1].toLowerCase();
  if (!host.endsWith(".com")) host = `${host}.oraclecloud.com`;
  return `https://${host}/hcmUI/CandidateExperience/en/sites/${m[2]}`;
}

/** The contract's reason code for a source the seed keeps off. */
function statusReason(c, reason) {
  if (!reason) return null;
  if (STATUS_REASONS.has(c.status_reason)) return c.status_reason;
  if (BLOCKED_STATUSES.has(c.scrape_status)) return BLOCKED_REASON[c.scrape_status];
  if (/robots_disallow/.test(reason)) return "robots_disallowed";
  return c.scrape_status === "js_only" ? "js_rendered" : "no_adapter";
}

/** Provider id and entry for one seed company, or a reason it cannot be scanned. */
export function resolveProvider(c) {
  const scan = c.scan && typeof c.scan === "object" ? c.scan : {};
  const careers = httpsUrl(scan.careers_url ?? c.careers_url)?.href;
  const extra = Object.fromEntries(Object.entries(scan).filter(([k]) => !SCAN_ONLY_KEYS.has(k) && k !== "careers_url" && k !== "api"));
  const withApi = (entry) => (scan.api ? { ...entry, api: httpsUrl(scan.api)?.href } : entry);
  let provider = typeof scan.provider === "string" ? scan.provider : null;
  const ats = str(c.ats).toLowerCase();
  // A verified public-endpoint recipe (rss, json-api or html-list block) recorded by the research pass.
  const recipe = c.scan_config && typeof c.scan_config === "object" ? c.scan_config : null;
  if (recipe && typeof recipe.provider === "string" && !SCAN_CONFIG_KEYS[recipe.provider]) return { reason: `provider_not_shipped:${recipe.provider}` };
  if (recipe && SCAN_CONFIG_KEYS[recipe.provider]) {
    // The recipe's own page wins: the page people use may be one robots.txt closes. Its disabled_reason keeps the source off.
    const { provider: id, disabled_reason: off, careers_url: page, ...block } = recipe;
    const listing = httpsUrl(page)?.href ?? careers;
    return { provider: id, entry: { ...(listing ? { careers_url: listing } : {}), [SCAN_CONFIG_KEYS[id]]: block }, recipe: true, ...(off ? { off: str(off) } : {}) };
  }

  if (!provider) {
    if (ATS_SLUG_PROVIDERS.has(ats)) provider = ats;
    else if (ats === "workday") provider = "workday";
    else if (ats === "oracle_hcm") provider = "oraclecloud";
    else if (ats === "successfactors") provider = "successfactors";
    else if (ats === "custom") provider = VENDOR_PATTERNS.find(([, re]) => re.test(str(c.ats_ref)))?.[0] ?? null;
  }
  if (!provider) return { reason: ats === "unknown" || !ats ? "unknown_ats" : `no_provider_for_${ats}` };
  if (!SHIPPED_PROVIDERS.has(provider)) return { reason: `provider_not_shipped:${provider}` };

  if (ATS_SLUG_PROVIDERS.has(provider)) {
    const slug = str(scan.slug ?? c.ats_ref).split(/[\s(]/)[0];
    if (!SLUG.test(slug)) return { reason: "bad_slug" };
    // A Teamtailor site on the company's own domain: the domain is the address, not a tenant name.
    if (provider === "teamtailor" && slug.includes(".")) return { provider, entry: { careers_url: `https://${slug}/` } };
    return { provider, entry: { slug } };
  }
  if (provider === "workday") {
    const url = workdayApi(c.ats_ref) ?? (/myworkdayjobs\.com|myworkdaysite\.com/.test(careers ?? "") ? careers : null);
    return url ? { provider, entry: { careers_url: url, workday_locations: WORKDAY_LOCATIONS } } : { reason: "workday_tenant_not_derivable" };
  }
  if (provider === "oraclecloud") {
    const url = oracleSite(c.ats_ref) ?? (/oraclecloud/.test(careers ?? "") ? careers : null);
    return url ? { provider, entry: { careers_url: url } } : { reason: "oracle_site_not_derivable" };
  }
  if (!careers && !scan.api) return { reason: "no_url" };
  return { provider, entry: withApi({ ...(careers ? { careers_url: careers } : {}), ...extra }) };
}

const KIND_OF = { rss: "rss", "json-api": "json_api", "html-list": "careers_page" };

/**
 * Rows for the `sources` table (contract Source minus `id`) plus a report of what was kept disabled.
 * @param {any[]} companies validated seed companies
 * @param {{ version: string, region: string, log?: (msg: string) => void }} ctx
 */
export function buildSources(companies, { version, region, log = () => {} }) {
  const used = new Set();
  const sources = [];
  const report = [];
  for (const c of companies) {
    let seedId = seedIdOf(c.name);
    for (let n = 2; used.has(seedId); n++) seedId = `${seedIdOf(c.name)}-${n}`;
    used.add(seedId);
    const resolved = resolveProvider(c);
    const status = c.scrape_status ?? null;
    const scan = c.scan && typeof c.scan === "object" ? c.scan : {};
    let reason = c.status_reason ? `status_reason:${c.status_reason}` : resolved.reason ?? (resolved.off ? `disabled:${resolved.off.slice(0, 120)}` : null);
    if (!reason && BLOCKED_STATUSES.has(status)) reason = `research_status_${status}`;
    if (!reason && scan.disabled_reason) reason = `disabled:${str(scan.disabled_reason).slice(0, 120)}`;
    if (!reason && status === "js_only" && !resolved.recipe && scan.public_api !== true && !ATS_SLUG_PROVIDERS.has(resolved.provider) && !["workday", "oraclecloud", "successfactors", "phenom", "eightfold", "radancy", "avature"].includes(resolved.provider)) reason = "js_only_no_public_api";
    if (!reason && str(c.kind) === "aggregator") reason = "aggregator_board";
    if (reason === "unknown_ats") log(`unknown ats for ${seedId}`);
    const enabled = !reason;
    if (reason) report.push({ seed_id: seedId, reason });
    sources.push({
      seed_id: seedId,
      seed_version: version,
      scope: "seed",
      region,
      name: str(c.name).slice(0, 200),
      sector: str(c.sector).split(",")[0].trim().slice(0, 80) || null,
      tier: Number.isInteger(c.tier) ? c.tier : null,
      is_agency: c.type === "agency" || c.type === "staffing" || c.type === "executive_search" || /recruit/.test(str(c.sector)),
      kind: resolved.provider ? (KIND_OF[resolved.provider] ?? "ats_api") : "careers_page",
      provider: resolved.provider ?? null,
      config: { entry: { name: str(c.name).slice(0, 200), ...(resolved.entry ?? (httpsUrl(c.careers_url) ? { careers_url: httpsUrl(c.careers_url).href } : {})) }, location_policy: "standard" },
      evidence: str(c.evidence).slice(0, 500) || null,
      // What the research saw is a hint for a source that is scanned; for one that is not, it would read as "works".
      scrape_status: enabled ? SCRAPE_STATUS[status] ?? null : null,
      verified_on: /^\d{4}-\d{2}-\d{2}$/.test(String(c.verified_on)) ? String(c.verified_on) : null,
      enabled,
      user_modified: false,
      retired: false,
      last_ok_at: null,
      fail_count: 0,
      job_family: null,
      status_reason: statusReason(c, reason),
    });
  }
  return { sources, report };
}

/** Load and validate every .yml in a seed folder; returns merged unique companies (first file wins a duplicate id). */
export async function loadSeedFolder(dir, { yamlParse } = {}) {
  const parse = yamlParse ?? (await import("yaml")).parse;
  const files = readdirSync(dir).filter((f) => f.endsWith(".yml")).sort((a, b) => (a === "uae-employers.yml" ? -1 : b === "uae-employers.yml" ? 1 : a.localeCompare(b)));
  const merged = [];
  const ids = new Set();
  const errors = [];
  let version = null;
  for (const f of files) {
    const doc = parse(readFileSync(join(dir, f), "utf8"));
    const v = validateSeedDoc(doc, f);
    errors.push(...v.errors);
    version ??= String(doc?.verified_on ?? "");
    for (const c of doc?.companies ?? []) {
      const id = seedIdOf(c?.name);
      if (!id || ids.has(id)) continue;
      ids.add(id);
      merged.push(c);
    }
  }
  return { companies: merged, errors, files, version };
}

export async function buildFolder(dir, opts = {}) {
  const folder = resolve(dir);
  const version = basename(folder);
  const region = basename(resolve(folder, ".."));
  const loaded = await loadSeedFolder(folder, opts);
  if (loaded.errors.length) throw new Error(`seed validation failed:\n${loaded.errors.join("\n")}`);
  const built = buildSources(loaded.companies, { version, region, log: opts.log });
  return { version, region, count: built.sources.length, ...built };
}

export const serialize = (built) => `${JSON.stringify({ seed_version: built.version, region: built.region, sources: built.sources }, null, 1)}\n`;

const isMain = process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href;
if (isMain) {
  const [cmd, ...args] = process.argv.slice(2);
  try {
    if (cmd === "validate") {
      const { parse } = await import("yaml");
      let bad = 0;
      for (const f of args) {
        const { errors } = validateSeedDoc(parse(readFileSync(f, "utf8")), basename(f));
        for (const e of errors) console.error(e);
        bad += errors.length;
      }
      process.exitCode = bad ? 1 : 0;
    } else if (cmd === "build") {
      process.stdout.write(serialize(await buildFolder(args[0])));
    } else if (cmd === "check") {
      const dir = resolve(args[0]);
      const built = await buildFolder(dir);
      const file = join(dir, "sources.json");
      const current = existsSync(file) ? readFileSync(file, "utf8") : "";
      if (current !== serialize(built)) { console.error("sources.json is stale: run `node tools/seeds.mjs build`"); process.exitCode = 1; }
    } else {
      console.error("usage: seeds.mjs validate <files> | build <dir> | check <dir>");
      process.exitCode = 2;
    }
  } catch (err) {
    console.error(String(err.message ?? err));
    process.exitCode = 1;
  }
}
