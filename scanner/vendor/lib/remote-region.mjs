// Derived from career-ops (c) Santiago Fernández de Valderrama, MIT. Adapted for the scanner sidecar; see vendor/VENDOR.md.
// lib/remote-region.mjs — per-source location policy "remote-region".
//
// The global UAE-first location_filter (portals.yml) admits a remote posting
// only when its location text names a region that includes the UAE (EMEA,
// MENA, Worldwide, ...). The Y Combinator and Hacker News sources say
// "Remote" with no region at all most of the time, and that is a different
// statement from "Remote (US only)". A source that opts in (its postings carry
// `locationPolicy: 'remote-region'`, see providers/yc-jobs.mjs and
// providers/hn-whoishiring.mjs) gets this extra rule:
//
//   remote AND not restricted to a region that excludes the UAE  -> pass.
//
// "Not restricted" means: worldwide / anywhere / global / EMEA / MENA / Middle
// East / GCC / UAE / Dubai / Abu Dhabi named, or no restriction stated at all.
// Restricted means the remote part names a country, region, city or time zone
// (US-only, Canada-only, EU-only, UK-only, "must be located in ...") and no
// UAE-inclusive term. Visa sponsorship alone does not lift a restriction: a
// "Remote (US)" role that sponsors a US visa still cannot be done from Dubai;
// only a UAE-inclusive term does.
//
// The rule is additive. It runs only after the normal filter said no, and only
// for a posting that carries the marker, so every other source behaves exactly
// as the global filter says. Text is data: it is length-capped and read with
// linear scans only.

export const REMOTE_REGION_POLICY = 'remote-region';

const MAX_TEXT = 2000;

const REMOTE_RE = /\b(?:remote(?:ly)?|work(?:ing)? from (?:home|anywhere)|wfh|telecommut\w*|anywhere|worldwide|world-wide)\b/i;
const NOT_REMOTE_RE = /\b(?:no|not|non|isn'?t|without)[\s-]+remote\b|\b(?:part(?:ly|ially)?|some|occasional(?:ly)?|limited)[\s-]+remote\b|\bremote\s+(?:is\s+)?(?:not|unavailable)\b|\bon-?site only\b|\bin[- ]person only\b/i;

// Terms that include somebody sitting in the UAE.
const OPEN_RE = /\b(?:worldwide|world-wide|global(?:ly)?|anywhere|emea|mena|middle east|gcc|gulf|uae|u\.a\.e\.?|united arab emirates|emirates|dubai|abu dhabi|abudhabi|sharjah|any (?:location|country|time ?zone))\b/i;

const US_AUTH_MARKER_RE = /\[US work authorization (?:required|only)\]/gi;

function esc(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }

// Country names from the runtime's CLDR data, minus the UAE.
function countryNames() {
  const out = new Set();
  try {
    const dn = new Intl.DisplayNames(['en'], { type: 'region' });
    for (let a = 65; a <= 90; a++) {
      for (let b = 65; b <= 90; b++) {
        const code = String.fromCharCode(a, b);
        if (code === 'AE') continue;
        let name;
        try { name = dn.of(code); } catch { continue; }
        if (name && name !== code && /^[A-Za-z][A-Za-z .'’&-]+$/.test(name)) out.add(name);
      }
    }
  } catch { /* Intl.DisplayNames unavailable: the alias list below still covers the common cases */ }
  return [...out];
}

const REGION_ALIASES = [
  'USA', 'U.S.', 'U.S.A.', 'United States', 'America', 'American', 'UK', 'U.K.', 'Britain', 'England', 'Scotland', 'Wales',
  'European Union', 'Europe', 'European', 'EEA', 'North America', 'Americas', 'AMER', 'LATAM', 'LatAm', 'Latin America', 'South America',
  'APAC', 'Asia Pacific', 'Asia-Pacific', 'Africa', 'Oceania', 'Nordics', 'Scandinavia', 'Benelux', 'DACH',
  'East Coast', 'West Coast', 'Pacific time', 'Eastern time', 'Central time', 'Mountain time',
  'Atlantic provinces', 'Ontario', 'Quebec',
];
const CITY_ALIASES = [
  'London', 'Paris', 'Berlin', 'Munich', 'Amsterdam', 'Dublin', 'Madrid', 'Barcelona', 'Lisbon', 'Zurich', 'Stockholm', 'Copenhagen',
  'Toronto', 'Vancouver', 'Montreal', 'New York', 'NYC', 'SF', 'San Francisco', 'Los Angeles', 'Boston', 'Seattle', 'Austin', 'Chicago',
  'Denver', 'Bangalore', 'Bengaluru', 'Mumbai', 'Delhi', 'Hyderabad', 'Sydney', 'Melbourne', 'Tokyo', 'Seoul', 'Tel Aviv',
];

const alt = (list) => list.map(esc).sort((x, y) => y.length - x.length).join('|');
const B = '(?<![\\p{L}\\p{N}])';
const A = '(?![\\p{L}\\p{N}])';
const COUNTRY_RE = new RegExp(`${B}(?:${alt([...countryNames(), ...REGION_ALIASES])})${A}`, 'iu');
const CITY_RE = new RegExp(`${B}(?:${alt(CITY_ALIASES)})${A}`, 'u');
// Upper-case tokens only, so "us" the pronoun and "in" the preposition never match.
const CODE_RE = /(?<![A-Za-z0-9])(?:US|UK|GB|EU|CA|MX|BR|CO|CL|PE|PH|SG|AU|NZ|DE|FR|ES|PT|NL|PL|RO|BG|HU|UA|CZ|IE|SE|DK|FI|CH|ZA|NG|KE|EG|TR|IL|JP|KR|CN|HK|TW|VN|TH|PK|BD|LK)(?![A-Za-z0-9])/;
// Ambiguous with English words: counted only in a parenthetical made of codes alone, "(IN)", "(IN; PH)".
const PAREN_ONLY_CODES = new Set(['IN', 'NO', 'AT', 'BE', 'IT', 'ID', 'MY', 'AR', 'MA', 'PA', 'LA', 'AM', 'DO']);

function splitTopLevel(text) {
  const out = [];
  let depth = 0;
  let cur = '';
  const sep = /^(?:\s+\/\s+|\s*\|\s*|\s*\n\s*|\s+(?:or|and|\+|&)\s+)/i;
  for (let i = 0; i < text.length;) {
    const ch = text[i];
    if (ch === '(' || ch === '[') depth++;
    else if ((ch === ')' || ch === ']') && depth > 0) depth--;
    if (depth === 0) {
      const m = sep.exec(text.slice(i, i + 12));
      if (m && m[0].length) {
        out.push(cur);
        cur = '';
        i += m[0].length;
        continue;
      }
    }
    cur += ch;
    i++;
  }
  out.push(cur);
  return out.map((s) => s.trim()).filter(Boolean);
}

function isRemoteSegment(seg) {
  return REMOTE_RE.test(seg) && !NOT_REMOTE_RE.test(seg);
}

function parenGroups(seg) {
  return [...seg.matchAll(/\(([^()]*)\)/g)].map((m) => m[1]);
}

function groupIsAllCodes(group) {
  const parts = group.split(/[;,/&+]|\s+or\s+|\s+and\s+/i).map((p) => p.trim()).filter(Boolean);
  return parts.length > 0 && parts.every((p) => /^[A-Z]{2,3}$/.test(p));
}

function namesRegion(seg) {
  const rest = seg.replace(/\bremote(?:ly)?\b/gi, ' ');
  if (COUNTRY_RE.test(rest) || CITY_RE.test(rest) || CODE_RE.test(rest)) return true;
  if (/\b(?:EST|EDT|PST|PDT|CST|CDT|MST|MDT)\b/.test(rest)) return true;
  return parenGroups(rest).some((g) => groupIsAllCodes(g)
    && g.split(/[;,/&+]|\s+or\s+|\s+and\s+/i).some((p) => PAREN_ONLY_CODES.has(p.trim())));
}

// A sibling like "Canada, US" or "EU": countries and regions only, no city.
function isPureRegionList(seg) {
  const parts = seg.split(/[,;&+]|\s+(?:and|or)\s+/i).map((p) => p.trim()).filter(Boolean);
  if (!parts.length) return false;
  return parts.every((p) => {
    const m = COUNTRY_RE.exec(p);
    if (m && m[0].length === p.length) return true;
    return /^[A-Z]{2}$/.test(p) && CODE_RE.test(p);
  });
}

/**
 * Read a location string: is the posting remote, and is it open to somebody in the UAE?
 * @param {unknown} location
 * @returns {{ remote: boolean, restricted: boolean, openToUae: boolean }}
 */
export function classifyRemote(location) {
  const none = { remote: false, restricted: false, openToUae: false };
  if (typeof location !== 'string' || !location.trim()) return none;
  let text = location.slice(0, MAX_TEXT).replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f]/g, ' ');
  const usAuth = US_AUTH_MARKER_RE.test(text);
  US_AUTH_MARKER_RE.lastIndex = 0;
  text = text.replace(US_AUTH_MARKER_RE, ' ').replace(/[ \t]+/g, ' ');
  const segments = splitTopLevel(text);
  const remoteSegments = segments.filter(isRemoteSegment);
  if (!remoteSegments.length) return none;

  // "anywhere in the US" restricts; plain "anywhere" does not.
  const openText = text.replace(/\banywhere\s+(?:in|within)\b/gi, ' in ');
  if (OPEN_RE.test(openText)) return { remote: true, restricted: false, openToUae: true };

  // A neighbouring part that scopes the whole posting: "Canada, US" next to a bare "Hybrid/Remote",
  // or "US-Based" / "ONSITE (UNITED STATES ONLY)".
  const siblingRegion = segments.some((s) => !remoteSegments.includes(s)
    && (isPureRegionList(s) || (namesRegion(s) && /\b(?:only|based|residents?|citizens?(?:hip)?|located|required)\b/i.test(s))));
  const open = remoteSegments.some((seg) => !(namesRegion(seg) || usAuth || siblingRegion));
  return { remote: true, restricted: !open, openToUae: open };
}

/**
 * Does this header field describe where the work happens (remote, onsite, hybrid, a UAE place, or a bare country list)?
 * Used by the sources to tell a location field from a role or prose field.
 * @param {unknown} text
 */
export function describesWorkLocation(text) {
  if (typeof text !== 'string' || !text.trim()) return false;
  const t = text.slice(0, MAX_TEXT);
  if (REMOTE_RE.test(t) || OPEN_RE.test(t)) return true;
  if (/\b(?:on-?site|hybrid|in[- ]office|in[- ]person)\b/i.test(t)) return true;
  return isPureRegionList(t);
}

/** Does the text name a UAE / Gulf place (so a posting is worth passing on even if not remote)? @param {unknown} text */
export function mentionsUae(text) {
  return typeof text === 'string' && /\b(?:uae|u\.a\.e|united arab emirates|emirates|dubai|abu dhabi|abudhabi|sharjah|middle east|mena|gcc|gulf)\b/i.test(text.slice(0, MAX_TEXT));
}

/**
 * Wrap the scan's location filter with the remote-region rule. Without the
 * marker on the posting the wrapper returns the base filter's answer.
 * @param {(location: string, url?: string, title?: string, job?: any) => boolean} baseFilter
 */
export function withRemoteRegionPolicy(baseFilter) {
  const wrapped = (location, url, title, job) => {
    if (baseFilter(location, url, title, job)) return true;
    if (job?.locationPolicy !== REMOTE_REGION_POLICY) return false;
    const verdict = classifyRemote(location);
    return verdict.remote && verdict.openToUae;
  };
  return Object.assign(wrapped, baseFilter);
}
