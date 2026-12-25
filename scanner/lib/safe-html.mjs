// Linear-time helpers for untrusted markup.
//
// Every function here makes a bounded number of passes over its input and never rescans a region it has
// already consumed, so hostile input ('<!--' repeated a million times, thousands of unclosed '<script',
// a tag that never closes) costs O(n). Inputs are clipped to a fixed budget first. Regexes with lazy
// quantifiers over the whole input (`.*?`, `[\s\S]*?`) are what froze the event loop in review and are
// deliberately not used here.
//
// These helpers produce plain text or inert markup for downstream code; they are not an HTML sanitizer.

/** Largest slice of any untrusted string that is ever scanned. */
export const INPUT_BUDGET = 256 * 1024;

export const clip = (value, max = INPUT_BUDGET) => {
  const s = typeof value === "string" ? value : value == null ? "" : String(value);
  return s.length > max ? s.slice(0, max) : s;
};

/**
 * Lowercase ASCII letters only, so the result has EXACTLY the same length and offsets as the input.
 * `toLowerCase()` is wrong for offset arithmetic: U+0130 (I with dot) lowercases to two code units, and
 * other characters (ß, ŉ, ligatures) change length too, which shifted every later offset in earlier versions.
 */
export const asciiLower = (text) => String(text).replace(/[A-Z]+/g, (m) => m.toLowerCase());

/** A `<` that can open a tag: followed by a letter, `/`, `!` or `?`. The regex engine skips everything else natively. */
const OPENER = /<[A-Za-z/!?]/g;
const nextOpener = (s, from) => { OPENER.lastIndex = from; const m = OPENER.exec(s); return m ? m.index : -1; };

const isTagStart = (c) => (c >= 65 && c <= 90) || (c >= 97 && c <= 122) || c === 47 || c === 33 || c === 63; // A-Z a-z / ! ?

/**
 * Replace every tag-like run (`<name ...>`, `</name>`, `<!-- ... -->`, `<!DOCTYPE ...>`, `<?...>`) with a
 * space. A comment ends at `-->`; an unterminated comment or tag swallows the rest of the input (as an
 * HTML parser would), so there is no rescanning.
 */
export function stripTags(input, max = INPUT_BUDGET) {
  const s = clip(input, max);
  let out = "";
  let copied = 0; // everything before this index has been written to `out`
  let i = 0;
  for (;;) {
    const lt = nextOpener(s, i); // a plain `<` stays in the text
    if (lt === -1) break;
    const end = s.startsWith("<!--", lt) ? s.indexOf("-->", lt + 4) : s.indexOf(">", lt + 1);
    out += `${s.slice(copied, lt)} `;
    if (end === -1) return out; // an unterminated comment or tag swallows the rest
    copied = i = end + (s.startsWith("<!--", lt) ? 3 : 1);
  }
  return out + s.slice(copied);
}

/**
 * Break every `<` that could still open a tag: one followed, after any run of whitespace and further `<`
 * (which become spaces themselves), by a letter, `/` or `!`. Walks right to left carrying "an opener follows",
 * so a cascade ('<<<a') is resolved in one linear pass instead of repeated rescans.
 */
export function defuseOpeners(text) {
  const s = String(text);
  const out = new Array(s.length);
  let openerFollows = false;
  for (let i = s.length - 1; i >= 0; i--) {
    const c = s.charCodeAt(i);
    if (c === 60) { // '<'
      if (openerFollows) out[i] = " ";
      else { out[i] = "<"; }
    } else {
      out[i] = s[i];
      if (c === 32 || (c >= 9 && c <= 13) || c === 0xa0 || c === 0x2028 || c === 0x2029 || c === 0xfeff || (c >= 0x2000 && c <= 0x200a) || c === 0x1680 || c === 0x202f || c === 0x205f || c === 0x3000) continue;
      openerFollows = isTagStart(c);
    }
  }
  return out.join("");
}

const ACTIVE = new Set(["script", "style", "iframe", "object", "embed", "noscript", "template"]);
const ACTIVE_FIRST = new Set([...ACTIVE].map((n) => n.charCodeAt(0)));
/** Remove inline event-handler attributes from one tag until none are left (removal can join pieces into a new one). */
function dropHandlers(tag) {
  let t = tag;
  for (let i = 0; i < 8; i++) {
    const next = t.replace(ON_ATTR, "");
    if (next === t) return t;
    t = next;
  }
  return t.replace(/\son[a-z]+\s*=/gi, " ");
}

const ON_ATTR = /\son[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)/gi;

/**
 * Remove active elements (script, style, iframe, object, embed, noscript, template, with their content)
 * and inline `on*` handlers; other markup is kept. One forward pass.
 */
export function removeActiveContent(input, max = INPUT_BUDGET, { dropComments = false } = {}) {
  const s = clip(input, max);
  const lower = asciiLower(s);
  let out = "";
  let copied = 0; // everything before this index has been written to `out`
  let i = 0;
  let gtCache = -2;
  let nextOn = lower.indexOf("on");
  const drop = (from, to) => { out += `${s.slice(copied, from)} `; copied = i = to; };
  for (;;) {
    const lt = nextOpener(s, i);
    if (lt === -1) break;
    if (s.startsWith("<!--", lt)) {
      const end = s.indexOf("-->", lt + 4);
      if (end === -1) return out + s.slice(copied, lt);
      if (dropComments) drop(lt, end + 3); else i = end + 3;
      continue;
    }
    let j = lt + 1;
    while (j < s.length && isWordChar(s.charCodeAt(j)) && s.charCodeAt(j) !== 95) j++;
    // Only a name starting with one of the active elements' first letters needs to be looked at closely.
    const first = lower.charCodeAt(lt + 1);
    const name = ACTIVE_FIRST.has(first) ? lower.slice(lt + 1, j) : "";
    if (name && ACTIVE.has(name)) {
      const close = lower.indexOf(`</${name}`, j);
      const gt = close === -1 ? -1 : s.indexOf(">", close);
      if (gt === -1) return out + s.slice(copied, lt); // unterminated: drop the rest
      drop(lt, gt + 1);
      continue;
    }
    if (s[lt + 1] === "/") {
      const closing = lower.slice(lt + 2, lt + 12).match(/^[a-z0-9]+/)?.[0];
      if (closing && ACTIVE.has(closing)) {
        const gt = s.indexOf(">", lt);
        if (gt === -1) return out + s.slice(copied, lt);
        drop(lt, gt + 1);
        continue;
      }
    }
    if (gtCache !== -1 && gtCache <= lt) gtCache = s.indexOf(">", lt + 1);
    if (gtCache === -1) return out + s.slice(copied, lt) + s.slice(lt).replace(/</g, " ");
    // A `<` inside a tag starts a new one (`<div<script>`): the first is plain text, so nothing can hide behind it.
    const nextLt = s.indexOf("<", lt + 1);
    if (nextLt !== -1 && nextLt < gtCache) { i = lt + 1; continue; }
    // Handlers can only be present where "on" appears inside this tag; a monotone pointer avoids rescanning.
    if (nextOn !== -1 && nextOn < lt) nextOn = lower.indexOf("on", lt);
    if (nextOn !== -1 && nextOn < gtCache) {
      const tag = s.slice(lt, gtCache + 1);
      const cleaned = dropHandlers(tag);
      if (cleaned !== tag) { out += s.slice(copied, lt) + cleaned; copied = gtCache + 1; }
    }
    i = gtCache + 1;
  }
  return out + s.slice(copied);
}

/** Text between `<name ...>` and `</name>` (first occurrence), or "". Case-insensitive, linear. */
export function elementInner(html, name, max = INPUT_BUDGET) {
  const s = clip(html, max);
  const lower = asciiLower(s);
  let from = 0;
  for (;;) {
    const open = lower.indexOf(`<${name}`, from);
    if (open === -1) return "";
    const after = lower.charCodeAt(open + 1 + name.length);
    // The character after the name must end it (space, '>', '/'): `<main` must not match `<mainframe`.
    if (!(after === 62 || after === 32 || after === 47 || after === 10 || after === 9 || after === 13)) { from = open + 1; continue; }
    const gt = s.indexOf(">", open);
    if (gt === -1) return "";
    const close = lower.indexOf(`</${name}`, gt + 1);
    return close === -1 ? s.slice(gt + 1) : s.slice(gt + 1, close);
  }
}

/** `content` of the first `<meta name|property="key" ...>`, linear. */
export function metaContent(html, key, max = INPUT_BUDGET) {
  const s = clip(html, max);
  const lower = asciiLower(s);
  let from = 0;
  while (from < s.length) {
    const open = lower.indexOf("<meta", from);
    if (open === -1) return "";
    const gt = s.indexOf(">", open);
    if (gt === -1) return "";
    const tag = s.slice(open, gt + 1);
    from = gt + 1;
    const nameAttr = /\b(?:property|name)\s*=\s*(?:"([^"]*)"|'([^']*)')/i.exec(tag);
    if ((nameAttr?.[1] ?? nameAttr?.[2] ?? "").toLowerCase() !== key.toLowerCase()) continue;
    const content = /\bcontent\s*=\s*(?:"([^"]*)"|'([^']*)')/i.exec(tag);
    return content ? (content[1] ?? content[2] ?? "") : "";
  }
  return "";
}

/**
 * Make every tag opener close before the next `<`: a `<` followed by a letter, `/` or `!` that has no `>`
 * before the following `<` (or no `>` at all) is written as `&lt;`. Afterwards a pattern such as
 * `<a\b[^>]*>` can only run to the end of its own tag, so it cannot rescan the page from every opener.
 * Comments are kept as they are when terminated and neutralised when not. One pass.
 */
export function normalizeMarkup(input, max = INPUT_BUDGET * 8) {
  const s = clip(input, max);
  let out = "";
  let copied = 0;
  let i = 0;
  let gtCache = -2;
  let noCommentEnd = false;
  for (;;) {
    const lt = s.indexOf("<", i);
    if (lt === -1) break;
    i = lt + 1;
    if (!isTagStart(s.charCodeAt(lt + 1))) continue;
    if (s.startsWith("<![CDATA[", lt)) {
      // CDATA is opaque text: skip to its end (an unterminated one runs to the end of the input).
      const end = s.indexOf("]]>", lt + 9);
      if (end === -1) break;
      i = end + 3;
      continue;
    }
    if (s.startsWith("<!--", lt)) {
      // Once one comment has no end, none after it can have one: do not search again.
      const end = noCommentEnd ? -1 : s.indexOf("-->", lt + 4);
      if (end === -1) { noCommentEnd = true; out += `${s.slice(copied, lt)}&lt;`; copied = lt + 1; continue; }
      i = end + 3;
      continue;
    }
    if (gtCache !== -1 && gtCache < lt) gtCache = s.indexOf(">", lt + 1);
    const nextLt = s.indexOf("<", lt + 1);
    if (gtCache === -1 || (nextLt !== -1 && nextLt < gtCache)) {
      out += `${s.slice(copied, lt)}&lt;`;
      copied = lt + 1;
    } else {
      i = gtCache + 1;
    }
  }
  return out + s.slice(copied);
}

/**
 * Non-overlapping blocks that start where the sticky `opener` matches and end at the first `closeStr` after
 * it. An opener with no closer ends the walk (nothing later can close either). Linear; at most `limit` blocks of at
 * most `maxBlock` each and `totalBudget` characters in all are returned, which also bounds the per-block regexes callers run.
 * @param {string} text @param {RegExp} opener global regex without lazy or nested quantifiers @param {string} closeStr
 * @returns {{index: number, text: string, match: RegExpExecArray}[]}
 */
export function blocksBetween(text, opener, closeStr, maxBlock = 8 * 1024, { limit = 400, totalBudget = 600 * 1024 } = {}) {
  const out = [];
  let pos = 0;
  let total = 0;
  while (out.length < limit && total < totalBudget) {
    opener.lastIndex = pos;
    const m = opener.exec(text);
    if (!m) break;
    const close = text.indexOf(closeStr, m.index + m[0].length);
    if (close === -1) break;
    const end = close + closeStr.length;
    if (end - m.index <= maxBlock) {
      out.push({ index: m.index, text: text.slice(m.index, end), match: m });
      total += end - m.index;
    }
    pos = end;
  }
  return out;
}

const isWordChar = (c) => (c >= 48 && c <= 57) || (c >= 65 && c <= 90) || c === 95 || (c >= 97 && c <= 122);

/**
 * The first `<name ...>inner</name>` in `text` (ASCII case-insensitive, `name` may contain `:`), or null.
 * Linear: one search for the opener, one for `>` and one for the closer; an element with no closer is null.
 * @returns {{attrs: string, inner: string, start: number, end: number} | null}
 */
export function firstElement(text, name, lower = asciiLower(text), from = 0) {
  const open = `<${asciiLower(name)}`;
  let at = from;
  for (;;) {
    const lt = lower.indexOf(open, at);
    if (lt === -1) return null;
    const after = lower.charCodeAt(lt + open.length);
    if (isWordChar(after)) { at = lt + 1; continue; }
    const gt = lower.indexOf(">", lt + open.length);
    if (gt === -1) return null;
    const closer = `</${asciiLower(name)}>`;
    const close = lower.indexOf(closer, gt + 1);
    if (close === -1) return null;
    return { attrs: text.slice(lt + open.length, gt), inner: text.slice(gt + 1, close), start: lt, end: close + closer.length };
  }
}

/**
 * Every non-overlapping `<name ...>...</name>` block (opener to closer, inclusive) up to `limit` blocks, each at most
 * `maxBlock` long (longer ones are skipped). A block whose closer is missing ends the walk. Linear.
 */
export function elementBlocks(text, name, { limit = 5000, maxBlock = 256 * 1024 } = {}) {
  const out = [];
  const lower = asciiLower(text);
  let from = 0;
  while (out.length < limit) {
    const el = firstElement(text, name, lower, from);
    if (!el) break;
    from = el.end;
    if (el.end - el.start <= maxBlock) out.push(text.slice(el.start, el.end));
  }
  return out;
}

/** Text of an XML field with a CDATA wrapper removed (anything else is returned unchanged). */
export function unwrapCdata(inner) {
  const t = String(inner).trim();
  return t.startsWith("<![CDATA[") && t.endsWith("]]>") ? t.slice(9, -3) : String(inner);
}

// ---- tag walking: the building blocks providers use instead of regexes with `[^>]*` or lazy any-character ----------------

/**
 * Opening tags of `text` in one forward pass: `{ name, start, end, attrs }` where `start` is the index of `<`, `end`
 * the index of the closing `>` and `attrs` the text between the name and `>`. A `<` that sits inside another tag
 * (`<a <b>`) starts a new one; a tag longer than `maxTag` or with no `>` is plain text. At most `limit` tags are
 * returned, so the work (and every regex a caller runs on one tag's attributes) is bounded. With `names` (lowercase)
 * only those tags are returned AND counted: over a whole page always pass it, or the menu uses up the limit and real
 * jobs are lost. The default limit is more than an 8 KiB card can hold (8192 / 3 characters).
 * @returns {{name: string, start: number, end: number, attrs: string}[]}
 */
export function openingTags(text, { limit = 3000, maxTag = 2048, names } = {}) {
  const s = String(text);
  const out = [];
  const nameStart = /<([A-Za-z][A-Za-z0-9:_-]*)/y;
  let i = 0;
  let gt = -2;
  while (out.length < limit) {
    const lt = s.indexOf("<", i);
    if (lt === -1) break;
    nameStart.lastIndex = lt;
    const m = nameStart.exec(s);
    if (!m) { i = lt + 1; continue; }
    if (gt !== -1 && gt <= lt) gt = s.indexOf(">", lt + 1);
    if (gt === -1) break;
    const nextLt = s.indexOf("<", lt + 1);
    if (nextLt !== -1 && nextLt < gt) { i = lt + 1; continue; }
    if (gt - lt > maxTag) { i = lt + 1; continue; }
    i = gt + 1;
    const name = asciiLower(m[1]);
    if (names && !names.includes(name)) continue;
    out.push({ name, start: lt, end: gt, attrs: s.slice(lt + m[0].length, gt) });
  }
  return out;
}

const attrPatterns = new Map();
/** Value of the first `name="..."` (or single-quoted) attribute in a tag's attribute text, or undefined. */
export function attrValue(attrs, name) {
  let re = attrPatterns.get(name);
  if (!re) {
    re = new RegExp(`(?:^|[\\s"'])${name.replace(/[^A-Za-z0-9_-]/g, "\\$&")}\\s*=\\s*(?:"([^"]*)"|'([^']*)')`, "i");
    attrPatterns.set(name, re);
  }
  const m = re.exec(String(attrs).slice(0, 2048));
  return m ? (m[1] ?? m[2] ?? "") : undefined;
}

/**
 * Text from `from` up to the nearest of the (lowercase) `closers`, or null when none follows. `lower` is the
 * ASCII-lowercased `text` (same offsets). Linear: one indexOf per closer.
 */
export function innerUntil(text, lower, from, closers) {
  let best = -1;
  for (const c of closers) {
    const at = lower.indexOf(c, from);
    if (at !== -1 && (best === -1 || at < best)) best = at;
  }
  return best === -1 ? null : text.slice(from, best);
}

/** Replace every tag (opening or closing) for which `replacer({name, closing})` returns a string; others stay. Linear. */
export function mapTags(input, replacer, max = INPUT_BUDGET) {
  const s = clip(input, max);
  const re = /<(\/?)([A-Za-z][A-Za-z0-9:_-]*)/g;
  let out = "";
  let copied = 0;
  let i = 0;
  let gt = -2;
  for (;;) {
    re.lastIndex = i;
    const m = re.exec(s);
    if (!m) break;
    if (gt !== -1 && gt <= m.index) gt = s.indexOf(">", m.index + 1);
    if (gt === -1) break;
    const replacement = replacer({ name: asciiLower(m[2]), closing: m[1] === "/" });
    if (typeof replacement === "string") {
      out += s.slice(copied, m.index) + replacement;
      copied = gt + 1;
    }
    i = gt + 1;
  }
  return out + s.slice(copied);
}

/** Remove every `<name ...>...</name>` element (content included); elements with no closer stay. Linear. */
export function removeElements(input, name, max = INPUT_BUDGET) {
  const s = clip(input, max);
  const lower = asciiLower(s);
  let out = "";
  let copied = 0;
  let from = 0;
  for (let n = 0; n < 5000; n++) {
    const el = firstElement(s, name, lower, from);
    if (!el) break;
    out += `${s.slice(copied, el.start)} `;
    copied = from = el.end;
  }
  return out + s.slice(copied);
}
