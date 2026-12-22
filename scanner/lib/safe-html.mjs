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

const isTagStart = (c) => (c >= 65 && c <= 90) || (c >= 97 && c <= 122) || c === 47 || c === 33 || c === 63; // A-Z a-z / ! ?

/**
 * Replace every tag-like run (`<name ...>`, `</name>`, `<!-- ... -->`, `<!DOCTYPE ...>`, `<?...>`) with a
 * space. A comment ends at `-->`; an unterminated comment or tag swallows the rest of the input (as an
 * HTML parser would), so there is no rescanning.
 */
export function stripTags(input, max = INPUT_BUDGET) {
  const s = clip(input, max);
  let out = "";
  let i = 0;
  for (;;) {
    const lt = s.indexOf("<", i);
    if (lt === -1 || lt === s.length - 1) { out += s.slice(i); break; }
    out += s.slice(i, lt);
    if (!isTagStart(s.charCodeAt(lt + 1))) { out += "<"; i = lt + 1; continue; }
    if (s.startsWith("<!--", lt)) {
      const end = s.indexOf("-->", lt + 4);
      if (end === -1) { out += " "; break; }
      out += " ";
      i = end + 3;
      continue;
    }
    const gt = s.indexOf(">", lt + 1);
    if (gt === -1) { out += " "; break; }
    out += " ";
    i = gt + 1;
  }
  return out;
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
  let i = 0;
  let gtCache = -2;
  for (;;) {
    const lt = s.indexOf("<", i);
    if (lt === -1) { out += s.slice(i); break; }
    out += s.slice(i, lt);
    if (s.startsWith("<!--", lt)) {
      const end = s.indexOf("-->", lt + 4);
      if (end === -1) break;
      out += dropComments ? " " : s.slice(lt, end + 3);
      i = end + 3;
      continue;
    }
    // A `<` that cannot start a tag name is plain text: the next `<` may be a real opener (`<<script>`).
    if (!isTagStart(s.charCodeAt(lt + 1))) { out += "<"; i = lt + 1; continue; }
    let j = lt + 1;
    while (j < s.length && /[A-Za-z0-9]/.test(s[j])) j++;
    const name = lower.slice(lt + 1, j);
    if (name && ACTIVE.has(name)) {
      const close = lower.indexOf(`</${name}`, j);
      if (close === -1) break; // unterminated: drop the rest
      const gt = s.indexOf(">", close);
      if (gt === -1) break;
      out += " ";
      i = gt + 1;
      continue;
    }
    if (s[lt + 1] === "/" ) {
      const close = lower.slice(lt + 2, lt + 12).match(/^[a-z0-9]+/)?.[0];
      if (close && ACTIVE.has(close)) {
        const gt = s.indexOf(">", lt);
        if (gt === -1) break;
        out += " ";
        i = gt + 1;
        continue;
      }
    }
    if (gtCache !== -1 && gtCache <= lt) gtCache = s.indexOf(">", lt + 1);
    if (gtCache === -1) { out += s.slice(lt).replace(/</g, " "); break; }
    // A `<` inside a tag starts a new one (`<div<script>`): the first is plain text, so nothing can hide behind it.
    const nextLt = s.indexOf("<", lt + 1);
    if (nextLt !== -1 && nextLt < gtCache) { out += "<"; i = lt + 1; continue; }
    out += dropHandlers(s.slice(lt, gtCache + 1));
    i = gtCache + 1;
  }
  return out;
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
 * it. An opener with no closer ends the walk (nothing later can close either). Linear.
 * @param {string} text @param {RegExp} opener global regex without lazy or nested quantifiers @param {string} closeStr
 * @returns {{index: number, text: string, match: RegExpExecArray}[]}
 */
export function blocksBetween(text, opener, closeStr, maxBlock = 16 * 1024) {
  const out = [];
  let pos = 0;
  for (;;) {
    opener.lastIndex = pos;
    const m = opener.exec(text);
    if (!m) break;
    const close = text.indexOf(closeStr, m.index + m[0].length);
    if (close === -1) break;
    const end = close + closeStr.length;
    if (end - m.index <= maxBlock) out.push({ index: m.index, text: text.slice(m.index, end), match: m });
    pos = end;
  }
  return out;
}
