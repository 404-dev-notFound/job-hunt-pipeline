// Derived from career-ops (c) Santiago Fernández de Valderrama, MIT. Adapted for the scanner sidecar; see vendor/VENDOR.md.
// @ts-check
// Minimal HTML tokenizer + CSS-selector engine for providers/html-list.mjs.
// The `_` prefix keeps _registry.mjs from loading this file as a provider.
//
// career-ops has no HTML parser dependency (package.json: js-yaml, undici,
// playwright, dotenv, @google/generative-ai), and a server-rendered job list
// needs only a small, predictable subset of HTML, so this is a deliberately
// small, safe parser rather than a new dependency:
//
//   - a forgiving tokenizer: comments, doctype and processing instructions are
//     skipped; <script>, <style>, <template>, <noscript>, <textarea> and <title>
//     content is raw text that never becomes elements (so markup inside a JS
//     string is never mistaken for a job card) and never becomes visible text;
//   - void elements, and implicit closing of li / p / option / tr / td / th /
//     dt / dd when the same tag opens again;
//   - a closing tag closes the nearest open element of that name; a stray one
//     is ignored; anything still open closes at end of input;
//   - bounded: at most MAX_NODES nodes and MAX_DEPTH nesting levels (deeper
//     elements are attached flat at the cap), and every walk is iterative, so
//     a hostile document cannot exhaust the stack.
//
// Selectors: comma lists; compound selectors of a tag (or `*`), `#id`,
// `.class`, `[attr]`, `[attr=v]`, `[attr*=v]`, `[attr^=v]`, `[attr$=v]`,
// `[attr~=v]`, `:first-of-type`, `:last-of-type`, `:nth-of-type(n)`,
// `:first-child`, `:last-child`, `:nth-child(n)`; combinators descendant
// (space) and child (`>`). A selector may start with `>` to mean "a child of
// the element it is evaluated against". Anything else throws, so a config
// typo fails loudly instead of matching nothing forever.
//
// Text: entities decoded with the shared decoder (providers/_html-entities.mjs),
// whitespace collapsed, control / zero-width / bidi characters dropped.

import { decodeEntities } from './_html-entities.mjs';

const VOID = new Set(['area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr']);
const RAW_TEXT = new Set(['script', 'style', 'template', 'noscript', 'textarea', 'title', 'xmp', 'iframe', 'svg']);
const HIDDEN_TEXT = new Set(['script', 'style', 'template', 'noscript', 'textarea', 'title', 'xmp', 'iframe', 'svg', 'head']);
const IMPLICIT_SELF_CLOSE = new Set(['li', 'p', 'option', 'tr', 'td', 'th', 'dt', 'dd']);
export const MAX_NODES = 200_000;
export const MAX_DEPTH = 256;

/**
 * @typedef {{ type: 'element', tag: string, attrs: Record<string, string>, children: Node[], parent: Element | null }} Element
 * @typedef {{ type: 'text', text: string, parent: Element | null }} TextNode
 * @typedef {Element | TextNode} Node
 */

const INVISIBLE_RE = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f­​-‏‪-‮⁠-⁤⁦-⁩﻿]/g;

/** Collapse whitespace and drop invisible characters. */
export function cleanText(value) {
  return String(value ?? '').replace(INVISIBLE_RE, '').replace(/[\s ]+/g, ' ').trim();
}

const ATTR_RE = /([^\s"'<>/=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;

function parseAttrs(src) {
  /** @type {Record<string, string>} */
  const attrs = Object.create(null);
  ATTR_RE.lastIndex = 0;
  let m;
  while ((m = ATTR_RE.exec(src)) !== null) {
    const name = m[1].toLowerCase();
    if (name in attrs) continue;
    const raw = m[2] ?? m[3] ?? m[4] ?? '';
    attrs[name] = decodeEntities(raw);
  }
  return attrs;
}

/**
 * Parse an HTML string into a light DOM tree.
 * @param {string} html
 * @returns {Element} root element (tag '#root')
 */
export function parseHtml(html) {
  const src = String(html ?? '');
  /** @type {Element} */
  const root = { type: 'element', tag: '#root', attrs: Object.create(null), children: [], parent: null };
  /** @type {Element[]} */
  const stack = [root];
  let nodes = 0;
  let i = 0;
  const top = () => stack[stack.length - 1];
  const addText = (text) => {
    if (!text || nodes >= MAX_NODES) return;
    nodes++;
    const parent = top();
    parent.children.push({ type: 'text', text, parent });
  };
  while (i < src.length && nodes < MAX_NODES) {
    const lt = src.indexOf('<', i);
    if (lt < 0) { addText(src.slice(i)); break; }
    if (lt > i) addText(src.slice(i, lt));
    if (src.startsWith('<!--', lt)) {
      const end = src.indexOf('-->', lt + 4);
      i = end < 0 ? src.length : end + 3;
      continue;
    }
    if (src[lt + 1] === '!' || src[lt + 1] === '?') {
      const end = src.indexOf('>', lt + 2);
      i = end < 0 ? src.length : end + 1;
      continue;
    }
    const close = src[lt + 1] === '/';
    const nameMatch = /^[A-Za-z][A-Za-z0-9:-]*/.exec(src.slice(lt + (close ? 2 : 1), lt + (close ? 2 : 1) + 64));
    if (!nameMatch) { addText('<'); i = lt + 1; continue; }
    const tag = nameMatch[0].toLowerCase();
    // Find the tag end, respecting quoted attribute values.
    let j = lt + (close ? 2 : 1) + nameMatch[0].length;
    let quote = '';
    let before = ''; // scanner patch: a quote opens a value only right after "="; a stray one (`href="x""`) used to swallow the rest of the page
    for (; j < src.length; j++) {
      const ch = src[j];
      if (quote) { if (ch === quote) { quote = ''; before = ch; } continue; }
      if ((ch === '"' || ch === "'") && before === '=') { quote = ch; continue; }
      if (ch === '>') break;
      if (ch !== ' ' && ch !== '\t' && ch !== '\n' && ch !== '\r') before = ch;
    }
    const inner = src.slice(lt + (close ? 2 : 1) + nameMatch[0].length, j);
    i = j + 1;
    if (close) {
      for (let k = stack.length - 1; k > 0; k--) {
        if (stack[k].tag === tag) { stack.length = k; break; }
      }
      continue;
    }
    if (IMPLICIT_SELF_CLOSE.has(tag) && top().tag === tag) stack.pop();
    const parent = top();
    /** @type {Element} */
    const el = { type: 'element', tag, attrs: parseAttrs(inner), children: [], parent };
    nodes++;
    parent.children.push(el);
    const selfClosing = /\/\s*$/.test(inner);
    if (VOID.has(tag) || selfClosing) continue;
    if (RAW_TEXT.has(tag)) {
      const endRe = new RegExp(`</${tag}\\s*>`, 'i');
      const rest = src.slice(i);
      const m = endRe.exec(rest);
      const body = m ? rest.slice(0, m.index) : rest;
      if (body) { nodes++; el.children.push({ type: 'text', text: body, parent: el }); }
      i = m ? i + m.index + m[0].length : src.length;
      continue;
    }
    if (stack.length < MAX_DEPTH) stack.push(el);
  }
  return root;
}

// ── selectors ──────────────────────────────────────────────────────────────

/**
 * @typedef {{ tag: string|null, id: string|null, classes: string[], attrs: {name: string, op: string, value: string}[], pseudos: {name: string, n: number}[] }} Compound
 * @typedef {{ compound: Compound, combinator: ' '|'>'|null }} Step
 * @typedef {{ scoped: boolean, steps: Step[] }} Complex
 */

function selectorError(sel, why) {
  return new Error(`html selector "${sel}": ${why}`);
}

/**
 * Parse a selector list.
 * @param {string} selector
 * @returns {Complex[]}
 */
export function parseSelector(selector) {
  const sel = String(selector ?? '').trim();
  if (!sel) throw selectorError(sel, 'empty selector');
  /** @type {Complex[]} */
  const list = [];
  let pos = 0;
  const peek = () => sel[pos];
  const skipWs = () => { let n = 0; while (pos < sel.length && /\s/.test(sel[pos])) { pos++; n++; } return n; };
  const ident = () => {
    const m = /^-?[A-Za-z_][A-Za-z0-9_-]*/.exec(sel.slice(pos));
    if (!m) throw selectorError(sel, `expected a name at position ${pos}`);
    pos += m[0].length;
    return m[0];
  };
  const parseCompound = () => {
    /** @type {Compound} */
    const c = { tag: null, id: null, classes: [], attrs: [], pseudos: [] };
    let any = false;
    if (peek() === '*') { pos++; any = true; } else if (/[A-Za-z]/.test(peek() || '')) { c.tag = ident().toLowerCase(); any = true; }
    for (;;) {
      const ch = peek();
      if (ch === '#') { pos++; c.id = ident(); any = true; continue; }
      if (ch === '.') { pos++; c.classes.push(ident()); any = true; continue; }
      if (ch === '[') {
        pos++; skipWs();
        const name = ident().toLowerCase(); skipWs();
        let op = ''; let value = '';
        const opMatch = /^(\*=|\^=|\$=|~=|=)/.exec(sel.slice(pos));
        if (opMatch) {
          op = opMatch[0]; pos += op.length; skipWs();
          const q = peek();
          if (q === '"' || q === "'") {
            const end = sel.indexOf(q, pos + 1);
            if (end < 0) throw selectorError(sel, 'unterminated attribute value');
            value = sel.slice(pos + 1, end); pos = end + 1;
          } else {
            const m = /^[^\]\s]+/.exec(sel.slice(pos));
            if (!m) throw selectorError(sel, 'missing attribute value');
            value = m[0]; pos += value.length;
          }
          skipWs();
        }
        if (peek() !== ']') throw selectorError(sel, 'unterminated attribute selector');
        pos++;
        c.attrs.push({ name, op, value });
        any = true;
        continue;
      }
      if (ch === ':') {
        pos++;
        const name = ident().toLowerCase();
        let n = 1;
        if (name === 'nth-of-type' || name === 'nth-child') {
          const m = /^\(\s*(\d+)\s*\)/.exec(sel.slice(pos));
          if (!m) throw selectorError(sel, `:${name} needs a positive integer, e.g. :${name}(2)`);
          n = Number(m[1]); pos += m[0].length;
          if (n < 1) throw selectorError(sel, `:${name} index starts at 1`);
        } else if (!['first-of-type', 'last-of-type', 'first-child', 'last-child'].includes(name)) {
          throw selectorError(sel, `unsupported pseudo-class :${name}`);
        }
        c.pseudos.push({ name, n });
        any = true;
        continue;
      }
      break;
    }
    if (!any) throw selectorError(sel, `unexpected "${peek() ?? 'end'}" at position ${pos}`);
    return c;
  };
  for (;;) {
    skipWs();
    /** @type {Complex} */
    const complex = { scoped: false, steps: [] };
    if (peek() === '>') { complex.scoped = true; pos++; skipWs(); }
    let combinator = null;
    for (;;) {
      const compound = parseCompound();
      complex.steps.push({ compound, combinator });
      const ws = skipWs();
      const ch = peek();
      if (ch === undefined || ch === ',') break;
      if (ch === '>') { pos++; skipWs(); combinator = '>'; continue; }
      if (ch === '+' || ch === '~') throw selectorError(sel, `sibling combinator "${ch}" is not supported`);
      if (ws > 0) { combinator = ' '; continue; }
      throw selectorError(sel, `unexpected "${ch}" at position ${pos}`);
    }
    list.push(complex);
    if (peek() === ',') { pos++; continue; }
    if (pos >= sel.length) break;
    throw selectorError(sel, `unexpected "${peek()}" at position ${pos}`);
  }
  return list;
}

/** @param {Element} el */
function elementSiblings(el) {
  return el.parent ? /** @type {Element[]} */ (el.parent.children.filter((c) => c.type === 'element')) : [el];
}

/** @param {Element} el @param {Compound} c */
function matchesCompound(el, c) {
  if (el.tag === '#root') return false;
  if (c.tag && el.tag !== c.tag) return false;
  if (c.id && el.attrs.id !== c.id) return false;
  if (c.classes.length) {
    const cls = String(el.attrs.class || '').split(/\s+/);
    for (const k of c.classes) if (!cls.includes(k)) return false;
  }
  for (const a of c.attrs) {
    const v = el.attrs[a.name];
    if (v === undefined) return false;
    switch (a.op) {
      case '': break;
      case '=': if (v !== a.value) return false; break;
      case '*=': if (!v.includes(a.value)) return false; break;
      case '^=': if (!v.startsWith(a.value)) return false; break;
      case '$=': if (!v.endsWith(a.value)) return false; break;
      case '~=': if (!v.split(/\s+/).includes(a.value)) return false; break;
      default: return false;
    }
  }
  for (const p of c.pseudos) {
    const sibs = elementSiblings(el);
    const ofType = p.name.endsWith('of-type') ? sibs.filter((s) => s.tag === el.tag) : sibs;
    const idx = ofType.indexOf(el);
    if (p.name.startsWith('first') && idx !== 0) return false;
    if (p.name.startsWith('last') && idx !== ofType.length - 1) return false;
    if (p.name.startsWith('nth') && idx !== p.n - 1) return false;
  }
  return true;
}

/**
 * Does `el` match `complex`, with matching ancestors bounded by `scope`?
 * @param {Element} el @param {Complex} complex @param {Element} scope
 */
function matchesComplex(el, complex, scope) {
  const steps = complex.steps;
  // Right-to-left with backtracking over descendant combinators.
  const match = (node, idx) => {
    if (!matchesCompound(node, steps[idx].compound)) return false;
    if (idx === 0) return complex.scoped ? node.parent === scope : isInside(node, scope);
    const comb = steps[idx].combinator;
    let p = node.parent;
    if (comb === '>') return p !== null && p !== scope && isInside(p, scope) && match(p, idx - 1);
    while (p && p !== scope) {
      if (match(p, idx - 1)) return true;
      p = p.parent;
    }
    return false;
  };
  return match(el, steps.length - 1);
}

/** @param {Element} node @param {Element} scope */
function isInside(node, scope) {
  let p = node.parent;
  while (p) { if (p === scope) return true; p = p.parent; }
  return false;
}

/** All elements under `scope` in document order (iterative). @param {Element} scope */
function descendants(scope, limit = Infinity) {
  /** @type {Element[]} */
  const out = [];
  const stack = [...scope.children].reverse();
  while (stack.length) {
    const n = stack.pop();
    if (!n || n.type !== 'element') continue;
    out.push(n);
    if (out.length >= limit) break;
    for (let k = n.children.length - 1; k >= 0; k--) stack.push(n.children[k]);
  }
  return out;
}

/**
 * Every element under `scope` matching `selector`, in document order.
 * @param {Element} scope @param {string | Complex[]} selector @returns {Element[]}
 */
export function selectAll(scope, selector, { limit = Infinity } = {}) {
  const list = typeof selector === 'string' ? parseSelector(selector) : selector;
  return descendants(scope, limit).filter((el) => list.some((cx) => matchesComplex(el, cx, scope)));
}

/** First match or null. @param {Element} scope @param {string | Complex[]} selector */
export function selectOne(scope, selector) {
  // Scanner patch: a card is small; looking at no more than 2000 of its descendants keeps nested, unclosed cards from
  // making every card scan the rest of the page.
  return selectAll(scope, selector, { limit: 2000 })[0] ?? null;
}

/**
 * Visible text of a node: decoded, whitespace-collapsed, without script/style.
 * @param {Node | null | undefined} node @returns {string}
 */
export function textOf(node, maxNodes = 20000) {
  if (!node) return '';
  if (node.type === 'text') return cleanText(decodeEntities(node.text));
  const parts = [];
  const stack = [node];
  let visited = 0;
  while (stack.length && visited++ < maxNodes) {
    const n = stack.pop();
    if (!n) continue;
    if (n.type === 'text') { parts.push(n.text); continue; }
    if (HIDDEN_TEXT.has(n.tag)) continue;
    if (n.tag === 'br' || n.tag === 'p' || n.tag === 'div' || n.tag === 'li') parts.push(' ');
    for (let k = n.children.length - 1; k >= 0; k--) stack.push(n.children[k]);
  }
  return cleanText(decodeEntities(parts.join('')));
}

/** Attribute value (decoded) or ''. @param {Node | null | undefined} node @param {string} name */
export function attrOf(node, name) {
  if (!node || node.type !== 'element') return '';
  return String(node.attrs[String(name).toLowerCase()] ?? '');
}
