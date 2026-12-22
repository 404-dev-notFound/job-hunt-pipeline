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

/** Break any `<` that still opens something tag-like (`<`, optional spaces, letter, slash or bang). */
export function defuseOpeners(text) {
  return String(text).replace(/<(?=\s*[A-Za-z/!])/g, " ");
}

const ACTIVE = new Set(["script", "style", "iframe", "object", "embed", "noscript", "template"]);
const ON_ATTR = /\son[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)/gi;

/**
 * Remove active elements (script, style, iframe, object, embed, noscript, template, with their content)
 * and inline `on*` handlers; other markup is kept. One forward pass.
 */
export function removeActiveContent(input, max = INPUT_BUDGET) {
  const s = clip(input, max);
  const lower = s.toLowerCase();
  let out = "";
  let i = 0;
  for (;;) {
    const lt = s.indexOf("<", i);
    if (lt === -1) { out += s.slice(i); break; }
    out += s.slice(i, lt);
    if (s.startsWith("<!--", lt)) {
      const end = s.indexOf("-->", lt + 4);
      if (end === -1) break;
      out += s.slice(lt, end + 3);
      i = end + 3;
      continue;
    }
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
    const gt = s.indexOf(">", lt + 1);
    if (gt === -1) { out += s.slice(lt).replace(/</g, " "); break; }
    out += s.slice(lt, gt + 1).replace(ON_ATTR, "");
    i = gt + 1;
  }
  return out;
}

/** Text between `<name ...>` and `</name>` (first occurrence), or "". Case-insensitive, linear. */
export function elementInner(html, name, max = INPUT_BUDGET) {
  const s = clip(html, max);
  const lower = s.toLowerCase();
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
  const lower = s.toLowerCase();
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
