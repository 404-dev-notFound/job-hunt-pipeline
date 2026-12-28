// Turns a posting's location text into the contract's `remoteScope` for sources whose location
// policy is "remote-region" (hn-whoishiring, yc-jobs). The remote/restricted/open decision is the
// vendored classifier (vendor/lib/remote-region.mjs); this module only names the scope.
//
//   open, nothing stated        -> ["worldwide"]
//   open, regions/places named  -> ["EMEA"], ["MENA"], ["GCC"], ["AE"], combinations (never with worldwide)
//   restricted                  -> country codes and regions the text names (["US", "CA"], ["EU"], ...)
//   remote but unresolvable     -> null (scope not stated); a trust flag says so
//   not remote                  -> null
//
// Text is data: the input is length-capped by the classifier and only linear scans are used.

import { classifyRemote } from "../vendor/lib/remote-region.mjs";

const MAX_TEXT = 2000;
const MAX_SCOPE = 10;

const REGION_WORDS = [
  [/(?<![\p{L}\p{N}])(?:worldwide|world-wide|global(?:ly)?|anywhere)(?![\p{L}\p{N}])/iu, "worldwide"],
  [/(?<![\p{L}\p{N}])emea(?![\p{L}\p{N}])/iu, "EMEA"],
  [/(?<![\p{L}\p{N}])(?:mena|middle east)(?![\p{L}\p{N}])/iu, "MENA"],
  [/(?<![\p{L}\p{N}])(?:gcc|gulf)(?![\p{L}\p{N}])/iu, "GCC"],
  [/(?<![\p{L}\p{N}])(?:uae|u\.a\.e\.?|united arab emirates|emirates|dubai|abu dhabi|abudhabi|sharjah)(?![\p{L}\p{N}])/iu, "AE"],
];

const ALIASES = [
  [/(?<![\p{L}\p{N}])(?:usa|u\.s\.a?\.?|united states|america|american)(?![\p{L}\p{N}])/iu, ["US"]],
  [/(?<![\p{L}\p{N}])(?:uk|u\.k\.|britain|england|scotland|wales|great britain)(?![\p{L}\p{N}])/iu, ["GB"]],
  [/(?<![\p{L}\p{N}])(?:european union|europe|european|eea)(?![\p{L}\p{N}])/iu, ["EU"]],
  [/(?<![\p{L}\p{N}])north america(?![\p{L}\p{N}])/iu, ["US", "CA", "MX"]],
  [/(?<![\p{L}\p{N}])americas(?![\p{L}\p{N}])/iu, ["AMERICAS"]],
  [/(?<![\p{L}\p{N}])(?:latam|latin america|south america)(?![\p{L}\p{N}])/iu, ["LATAM"]],
  [/(?<![\p{L}\p{N}])(?:apac|asia[- ]pacific)(?![\p{L}\p{N}])/iu, ["APAC"]],
  [/(?<![\p{L}\p{N}])(?:ontario|quebec|atlantic provinces)(?![\p{L}\p{N}])/iu, ["CA"]],
  [/(?<![\p{L}\p{N}])(?:east coast|west coast)(?![\p{L}\p{N}])/iu, ["US"]],
  [/\b(?:EST|EDT|PST|PDT|CST|CDT|MST|MDT)\b/, ["US", "CA"]],
  [/(?<![\p{L}\p{N}])(?:pacific|eastern|central|mountain) time(?![\p{L}\p{N}])/iu, ["US", "CA"]],
];

const CITIES = {
  London: "GB", Paris: "FR", Berlin: "DE", Munich: "DE", Amsterdam: "NL", Dublin: "IE", Madrid: "ES", Barcelona: "ES", Lisbon: "PT",
  Zurich: "CH", Stockholm: "SE", Copenhagen: "DK", Toronto: "CA", Vancouver: "CA", Montreal: "CA", "New York": "US", NYC: "US",
  SF: "US", "San Francisco": "US", "Los Angeles": "US", Boston: "US", Seattle: "US", Austin: "US", Chicago: "US", Denver: "US",
  Bangalore: "IN", Bengaluru: "IN", Mumbai: "IN", Delhi: "IN", Hyderabad: "IN", Sydney: "AU", Melbourne: "AU", Tokyo: "JP", Seoul: "KR",
  "Tel Aviv": "IL",
};

const CODE_WORDS = /(?<![A-Za-z0-9])(US|CA|MX|BR|CO|CL|PE|PH|SG|AU|NZ|DE|FR|ES|PT|NL|PL|RO|BG|HU|UA|CZ|IE|SE|DK|FI|CH|ZA|NG|KE|EG|TR|IL|JP|KR|CN|HK|TW|VN|TH|PK|BD|LK)(?![A-Za-z0-9])/g;
const SPECIAL_CODES = [[/(?<![A-Za-z0-9])UK(?![A-Za-z0-9])/, "GB"], [/(?<![A-Za-z0-9])GB(?![A-Za-z0-9])/, "GB"], [/(?<![A-Za-z0-9])EU(?![A-Za-z0-9])/, "EU"]];

let nameToCode = null;
function countryNames() {
  if (nameToCode) return nameToCode;
  nameToCode = [];
  try {
    const dn = new Intl.DisplayNames(["en"], { type: "region" });
    for (let a = 65; a <= 90; a++) {
      for (let b = 65; b <= 90; b++) {
        const code = String.fromCharCode(a, b);
        if (code === "AE") continue;
        let name;
        try { name = dn.of(code); } catch { continue; }
        if (name && name !== code && /^[A-Za-z][A-Za-z .'’&-]+$/.test(name)) nameToCode.push([name, code]);
      }
    }
  } catch { /* the alias list still covers the common cases */ }
  nameToCode.sort((x, y) => y[0].length - x[0].length);
  return nameToCode;
}

const escapeRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const wordAt = (text, word, flags = "iu") => new RegExp(`(?<![\\p{L}\\p{N}])${escapeRe(word)}(?![\\p{L}\\p{N}])`, flags).test(text);

/**
 * @param {unknown} location
 * @param {{explicitRemote?: boolean}} [options]
 * @returns {{ scope: string[] | null, remote: boolean, unresolved: boolean }}
 */
export function remoteScopeOf(location, { explicitRemote = false } = {}) {
  const verdict = classifyRemote(location);
  if (!explicitRemote && !verdict.remote) return { scope: null, remote: false, unresolved: false };
  const text = String(location ?? "").slice(0, MAX_TEXT);
  const found = new Set();

  if (!explicitRemote && verdict.openToUae) {
    for (const [re, token] of REGION_WORDS) if (re.test(text)) found.add(token);
    if (found.has("worldwide")) return { scope: ["worldwide"], remote: true, unresolved: false };
    if (found.size === 0) return { scope: ["worldwide"], remote: true, unresolved: false };
    return { scope: [...found].slice(0, MAX_SCOPE), remote: true, unresolved: false };
  }

  if (explicitRemote) {
    for (const [re, token] of REGION_WORDS) if (re.test(text)) found.add(token);
  }
  if (/\[US work authorization (?:required|only)\]/i.test(text)) found.add("US");
  for (const [re, codes] of ALIASES) if (re.test(text)) for (const c of codes) found.add(c);
  for (const [name, code] of countryNames()) if (wordAt(text, name)) found.add(code);
  for (const [city, code] of Object.entries(CITIES)) if (wordAt(text, city, "u")) found.add(code);
  for (const m of text.matchAll(CODE_WORDS)) found.add(m[1]);
  for (const [re, code] of SPECIAL_CODES) if (re.test(text)) found.add(code);
  if (explicitRemote && found.size > 1) found.delete("worldwide");
  const scope = [...found].slice(0, MAX_SCOPE);
  return scope.length ? { scope, remote: true, unresolved: false } : { scope: null, remote: true, unresolved: true };
}
