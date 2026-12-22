// Derived from ai-job-search (c) Mads Lorentzen, MIT (.agents/skills/linkedin-search/cli/src/helpers.ts and
// commands/detail.ts at d554e79), ported from Bun/TypeScript to plain Node 22 ESM. Only the parsing of LinkedIn's
// public "jobs-guest" HTML is ported here; fetching, pacing and stop rules are new (see fetch.js, pacing.js).
//
// Everything parsed here is third-party text: it is reduced to plain data and never treated as an instruction.

export const SEARCH_URL = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search";
export const DETAIL_URL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting";

export function extractDivContent(html, className) {
  const escaped = className.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const open = new RegExp(`<div[^>]*class="[^"]*${escaped}[^"]*"[^>]*>`, "i").exec(html);
  if (!open) return null;
  let i = open.index + open[0].length;
  let depth = 1;
  while (depth > 0 && i < html.length) {
    const nextOpen = html.indexOf("<div", i);
    const nextClose = html.indexOf("</div>", i);
    if (nextClose === -1) return null;
    if (nextOpen !== -1 && nextOpen < nextClose) {
      depth++;
      i = nextOpen + 4;
    } else {
      depth--;
      i = nextClose + 6;
    }
  }
  return html.slice(open.index + open[0].length, i - 6);
}

function numericEntity(codePoint) {
  return codePoint >= 0 && codePoint <= 0x10ffff ? String.fromCodePoint(codePoint) : "";
}

export function decodeHtmlEntities(text) {
  // `&amp;` is decoded LAST so that "&amp;lt;" becomes the text "&lt;" and is never decoded a second time.
  return text
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&apos;/g, "'")
    .replace(/&#(\d+);/g, (_, dec) => numericEntity(parseInt(dec, 10)))
    .replace(/&#[xX]([0-9a-fA-F]+);/g, (_, hex) => numericEntity(parseInt(hex, 16)))
    .replace(/&nbsp;/g, " ")
    .replace(/&amp;/g, "&");
}

// Characters a reader never sees but a model does: C0/C1 controls (except tab, newline, CR), soft hyphen, bidi
// controls, zero-width characters, BOM, variation selectors and Unicode tag characters (U+E0000-E007F).
const INVISIBLE_CHARS = new RegExp(
  "[\\u0000-\\u0008\\u000B\\u000C\\u000E-\\u001F\\u007F-\\u009F\\u00AD\\u061C\\u180E\\u200B-\\u200F\\u202A-\\u202E" +
    "\\u2060-\\u206F\\uFE00-\\uFE0F\\uFEFF\\u{E0000}-\\u{E007F}\\u{E0100}-\\u{E01EF}]",
  "gu",
);

export function stripInvisible(value) {
  if (typeof value === "string") return value.replace(INVISIBLE_CHARS, "");
  if (Array.isArray(value)) return value.map(stripInvisible);
  if (value !== null && typeof value === "object" && Object.getPrototypeOf(value) === Object.prototype) {
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, stripInvisible(v)]));
  }
  return value;
}

const VOID_TAGS = new Set(["area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"]);

function isHiddenTag(attrs) {
  for (const m of attrs.matchAll(/([^\s"'=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?/g)) {
    const name = m[1].toLowerCase();
    const value = m[2] ?? m[3] ?? m[4] ?? "";
    if (name === "hidden") return true;
    if (name === "style" && /(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden|mso-hide\s*:\s*all)\b/i.test(value)) return true;
  }
  return false;
}

// Drops comments, script/style/template blocks and elements marked hidden before tags are stripped.
export function visibleHtml(html) {
  const src = html
    .replace(/<!--[\s\S]*?(?:-->|$)/g, "")
    .replace(/<(script|style|template)\b[^>]*>[\s\S]*?(?:<\/\1\s*>|$)/gi, "");
  const open = /<([a-zA-Z][a-zA-Z0-9-]*)(\s[^>]*)?>/g;
  const kept = [];
  let from = 0;
  let m;
  while ((m = open.exec(src)) !== null) {
    if (!m[2] || !isHiddenTag(m[2])) continue;
    const tag = m[1].toLowerCase();
    let end = open.lastIndex;
    if (!VOID_TAGS.has(tag) && !m[0].endsWith("/>")) {
      const same = new RegExp(`<(/?)${tag}\\b[^>]*>`, "gi");
      same.lastIndex = end;
      end = src.length; // an unclosed hidden element runs to the end: fail closed
      let depth = 1;
      let s;
      while ((s = same.exec(src)) !== null) {
        if (s[1]) depth--;
        else if (!s[0].endsWith("/>")) depth++;
        if (depth === 0) {
          end = same.lastIndex;
          break;
        }
      }
    }
    kept.push(src.slice(from, m.index));
    from = end;
    open.lastIndex = end;
  }
  kept.push(src.slice(from));
  return kept.join("");
}

function stripTags(html) {
  return visibleHtml(html).replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
}

function clean(html) {
  return decodeHtmlEntities(stripTags(html));
}

// Parsers look at the first 300 KB only: real guest pages are far smaller, and a hostile or broken 2 MB page must not
// make the regular expressions below run for minutes.
export const MAX_PARSE_CHARS = 300_000;

export function parseJobCards(html) {
  html = html.slice(0, MAX_PARSE_CHARS);
  const results = [];
  for (const chunk of html.split(/data-entity-urn="urn:li:jobPosting:/).slice(1)) {
    const idMatch = chunk.match(/^(\d+)/);
    if (!idMatch) continue;
    const id = idMatch[1];
    const link = chunk.match(/class="base-card__full-link[^"]*"[^>]*href="([^"]+)"/i);
    let title = null;
    const h3 = chunk.match(/class="base-search-card__title"[^>]*>([\s\S]*?)<\/h3>/i);
    if (h3) title = clean(h3[1]);
    if (!title) {
      const sr = chunk.match(/class="sr-only"[^>]*>([\s\S]*?)<\/span>/i);
      if (sr) title = clean(sr[1]);
    }
    if (!title) continue;
    let company = null;
    const sub = chunk.match(/class="base-search-card__subtitle"[^>]*>([\s\S]*?)<\/h4>/i);
    if (sub) company = clean(sub[1]) || null;
    const loc = chunk.match(/class="job-search-card__location"[^>]*>([\s\S]*?)<\/span>/i);
    const date = chunk.match(/class="job-search-card__listdate[^"]*"[^>]*datetime="([^"]+)"/i);
    results.push({
      id, title, company,
      location: loc ? clean(loc[1]) || null : null,
      date: date ? date[1] : null,
      url: link ? decodeHtmlEntities(link[1]).split("?")[0] : `https://www.linkedin.com/jobs/view/${id}`,
    });
  }
  return results;
}

export function parseJobDetail(html, id) {
  html = html.slice(0, MAX_PARSE_CHARS);
  const title = html.match(/class="(?:top-card-layout__title|topcard__title)[^"]*"[^>]*>([\s\S]*?)<\/h[12]>/i)?.[1];
  const org = html.match(/class="topcard__org-name-link[^"]*"[^>]*href="([^"]+)"[^>]*>([\s\S]*?)<\/a>/i);
  const loc = html.match(/class="topcard__flavor topcard__flavor--bullet"[^>]*>([\s\S]*?)<\/span>/i);
  let description = null;
  const descHtml = extractDivContent(html, "show-more-less-html__markup") ?? extractDivContent(html, "description__text");
  if (descHtml) {
    const withBreaks = visibleHtml(descHtml)
      .replace(/\s+/g, " ")
      .replace(/<\s*br\s*\/?>/gi, "\n")
      .replace(/<\/(p|li|ul|ol|div|h\d)>/gi, "\n");
    description = withBreaks.split("\n").map(clean).join("\n").replace(/\n{3,}/g, "\n\n").trim() || null;
  }
  const criteria = Object.create(null);
  const itemRe =
    /class="description__job-criteria-subheader"[^>]*>([\s\S]*?)<\/h3>[\s\S]*?class="description__job-criteria-text[^"]*"[^>]*>([\s\S]*?)<\/span>/gi;
  let cm;
  while ((cm = itemRe.exec(html)) !== null) criteria[clean(cm[1]).toLowerCase()] = clean(cm[2]);
  // "No longer accepting applications" is looked for in the top card only; absence of the banner is not proof of life.
  const descStart = html.search(/class="(?:show-more-less-html__markup|description__text)/i);
  const topcard = descStart === -1 ? html : html.slice(0, descStart);
  return {
    id,
    title: title ? clean(title) : null,
    company: org ? clean(org[2]) || null : null,
    location: loc ? clean(loc[1]) || null : null,
    url: `https://www.linkedin.com/jobs/view/${id}`,
    description,
    employmentType: criteria["employment type"] ?? null,
    isActive: !/closed-job__flavor|no longer accepting applications/i.test(topcard),
  };
}

const LINKEDIN_HOST = /(^|\.)linkedin\.com$/i;

// A raw id, a job URN, or a linkedin.com job-view URL; any other host is rejected (look-alike hosts included).
export function normalizeId(input) {
  const trimmed = String(input).trim();
  const urn = trimmed.match(/urn:li:jobPosting:(\d+)/);
  if (urn) return urn[1];
  if (/^\d{6,15}$/.test(trimmed)) return trimmed;
  if (/^https?:\/\//i.test(trimmed)) {
    let parsed;
    try {
      parsed = new URL(trimmed);
    } catch {
      return null;
    }
    if (!LINKEDIN_HOST.test(parsed.hostname) || parsed.username || parsed.password) return null;
    const path = parsed.pathname.match(/\/jobs\/view\/(?:[^/]*-)?(\d{6,15})\/?$/);
    return path ? path[1] : null;
  }
  return null;
}

export function jobageToTPR(days) {
  if (!Number.isInteger(days) || days <= 0 || days >= 9999) return null;
  return `r${days * 86400}`;
}

export function workTypeFlag(mode) {
  return { onsite: "1", "on-site": "1", remote: "2", hybrid: "3" }[String(mode || "").toLowerCase()] ?? null;
}
