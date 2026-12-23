// Derived from career-ops (c) Santiago Fernández de Valderrama, MIT. Adapted for the scanner sidecar; see vendor/VENDOR.md.
// @ts-check
// Shared HTML → plain-text pipeline for providers whose payloads embed
// description markup. Greenhouse's contentToText was the first instance;
// this is the extracted form so later providers cannot grow a divergent
// copy — same rationale that produced _html-entities when entity decoders
// drifted across four files (#1555/#1639/#2623).
import { decodeEntities } from './_html-entities.mjs';
import { clip, stripTags, removeActiveContent, INPUT_BUDGET } from '../../lib/safe-html.mjs';

// Capped like greenhouse/alibaba full-text JDs: a 10 KB/posting body is
// normal on these boards, and scan payloads must stay sane.
export const DESCRIPTION_CAP = 12000; // scanner patch: contract allows 12000 chars (upstream 4000)

// A tag ends at an unquoted `>`. Attribute values may contain angle brackets,
// so the common `<[^>]+>` shortcut can stop midway through a tag and expose
// the remaining attributes as description text. Requiring content between the
// brackets preserves a literal `<>`, as the old matcher did.
//
// A tag also has to START like one: `<` followed by a letter, `/`, `!` or `?`,
// the only openers an HTML tokenizer reads as markup. Without that, every
// strip after a decode read prose as a tag: a JD saying `teams of &lt;10
// engineers` decoded to `<10 engineers`, and everything from there to the
// next `>` (a `&gt;150k` paragraphs later) was deleted, sponsorship sentence
// included. `<script`, `</p`, `<!--` still match, so double-encoded active
// markup stays inert.

/**
 * Scanner patch: linear-time (lib/safe-html.mjs). The upstream regexes backtrack quadratically on hostile
 * input ('<!--' or '<a ' repeated), which freezes the single event loop.
 * @param {string} content
 */
function stripMarkup(content, budget = INPUT_BUDGET) {
  return stripTags(removeActiveContent(content, budget), budget);
}

/**
 * Entity-decoded markup → stripped plain text.
 *
 * Double-decode: the payload often carries entity-escaped tags (`&lt;p&gt;`),
 * so the first pass reveals real tags, and text-level entities (`&amp;`,
 * `&#39;`) only become decodable once those tags are gone. Plain text is what
 * the description-consuming filters match against — substring matching over
 * raw HTML misses keywords split by a tag and pads matches into attribute
 * soup.
 *
 * Exported for tests.
 *
 * @param {unknown} content
 * @param {{cap?: number}} [options] - `cap`: maximum length of the result,
 *   DESCRIPTION_CAP by default. A provider that has always passed a JD
 *   through whole passes `Infinity`.
 * @returns {string}
 */
export function htmlToText(content, { cap = DESCRIPTION_CAP, budget = INPUT_BUDGET } = {}) {
  if (typeof content !== 'string' || !content) return '';
  content = clip(content, budget);
  // Strip literal markup before decoding: quote entities inside a quoted
  // attribute are data, and decoding them first would turn them into false
  // delimiters. Each decode is followed by a strip so double-encoded active
  // markup cannot become the final plain-text output. A final incomplete tag
  // opener has no closing `>` for stripMarkup() to consume, so drop only its
  // leading angle bracket; this keeps the text visible while making it inert.
  // Scanner patch: same strip, decode, strip, decode, strip sequence, but a round whose decode changed nothing
  // cannot reveal new markup, so it is skipped (each pass over a 2 MiB page costs tens of milliseconds).
  let text = stripMarkup(content, budget);
  for (let round = 0; round < 2; round++) {
    const decoded = decodeEntities(text);
    if (decoded === text) break;
    text = stripMarkup(decoded, budget);
  }
  return text
    .replace(/<(?=\/?[a-z!?])/gi, '')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, cap);
}

/**
 * Collapse a markup fragment to its visible text.
 * Comments are stripped FIRST: the anchor bodies carry `<!-- d ico postulez -->`
 * between the title and a spacer image, and a naive tag strip would leave the
 * comment body sitting inside the title.
 * @param {string} fragment
 * @returns {string}
 */
export function visibleText(fragment) {
  return decodeEntities(
    stripTags(String(fragment ?? '')),
  )
    .replace(/\s+/g, ' ')
    .trim();
}

