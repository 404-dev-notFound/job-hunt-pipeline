// NDJSON line serialisation with the A5 caps.
//
// Rules (contract: scanner.schema.json x-max-ndjson-line-bytes, models.py MAX_NDJSON_LINE_BYTES):
//  - a line is at most 1 MiB measured in UTF-8 BYTES, newline included;
//  - field caps are applied by UTF-16 units (stricter than the contract's code points) BEFORE
//    serialising, then the serialised bytes are measured again; an oversize line shrinks its
//    largest text fields (raw HTML first) and is dropped only if it still does not fit;
//  - no lone surrogates survive (they would not round-trip through Python's json/UTF-8);
//  - U+2028, U+2029, U+0085 and the other characters Python's str.splitlines() treats as line
//    breaks are written as \u escapes so a naive line reader never splits a record.

export const MAX_LINE_BYTES = 1024 * 1024;

const SPLITTER_CHARS = /[\u0085\u2028\u2029\u000b\u000c\u001c\u001d\u001e]/g;
const SPLITTER_ESCAPE = (c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, "0")}`;

/** Remove unpaired surrogates (String.prototype.toWellFormed would substitute U+FFFD; we drop). */
export function dropLoneSurrogates(text) {
  return String(text).replace(/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/g, "");
}

/** Truncate to at most `max` UTF-16 units without splitting a surrogate pair. */
export function truncateUnits(text, max) {
  let out = dropLoneSurrogates(text);
  if (out.length <= max) return out;
  out = out.slice(0, max);
  const last = out.charCodeAt(out.length - 1);
  if (last >= 0xd800 && last <= 0xdbff) out = out.slice(0, -1);
  return out;
}

/** Serialise one object as a single NDJSON line (newline terminated). Does not enforce the cap. */
export function serialize(obj) {
  return `${JSON.stringify(obj).replace(SPLITTER_CHARS, SPLITTER_ESCAPE)}\n`;
}

export const lineBytes = (line) => Buffer.byteLength(line, "utf8");

/**
 * Serialise a job line, shrinking text until it fits. Returns the line, or null when even the
 * minimal form is over the cap (the caller counts and skips it).
 * @param {{type: string, source_id: number, job: Record<string, any>}} line
 */
export function fitJobLine(line) {
  let text = serialize(line);
  if (lineBytes(text) <= MAX_LINE_BYTES) return text;
  const job = { ...line.job };
  const shrink = (field, floor) => {
    while (lineBytes(text) > MAX_LINE_BYTES && typeof job[field] === "string" && job[field].length > floor) {
      job[field] = truncateUnits(job[field], Math.max(floor, Math.floor(job[field].length / 2)));
      text = serialize({ ...line, job });
    }
  };
  if (job.descriptionHtmlRaw) {
    shrink("descriptionHtmlRaw", 0);
    if (lineBytes(text) > MAX_LINE_BYTES) {
      job.descriptionHtmlRaw = null;
      text = serialize({ ...line, job });
    }
  }
  shrink("descriptionText", 0);
  return lineBytes(text) <= MAX_LINE_BYTES ? text : null;
}

/** Serialise a non-job line; these are small by construction. Throws if one is not. */
export function fitSmallLine(obj) {
  const text = serialize(obj);
  if (lineBytes(text) > MAX_LINE_BYTES) throw new RangeError("ndjson line exceeds the cap");
  return text;
}
