import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { fitJobLine, serialize, lineBytes, truncateUnits, dropLoneSurrogates, MAX_LINE_BYTES } from "../lib/ndjson.mjs";
import { validateLine, validate, schema } from "./helpers/schema.mjs";

const FIXTURE = fileURLToPath(new URL("../../backend/contracts/fixtures/scanner_stream.ndjson", import.meta.url));

test("schema helper accepts every line of the contract fixture stream and rejects mutations", () => {
  const lines = readFileSync(FIXTURE, "utf8").trim().split("\n").map((l) => JSON.parse(l));
  assert.ok(lines.length >= 8);
  for (const l of lines) assert.deepEqual(validateLine(l), [], JSON.stringify(l).slice(0, 80));
  const bad = structuredClone(lines[0]);
  bad.job.extra = 1;
  assert.notDeepEqual(validateLine(bad), []);
  const bad2 = structuredClone(lines[0]);
  bad2.job.url = null;
  assert.notDeepEqual(validateLine(bad2), []);
  assert.equal(schema["x-max-ndjson-line-bytes"], MAX_LINE_BYTES);
});

const baseJob = () => ({
  title: "ML Engineer", url: "https://jobs.example.com/1", applyUrl: null, company: "Acme", location: null, locations: [], country: null,
  workplaceType: null, postedAt: null, closesAt: null, requisitionId: null, language: null, listingIdentity: null, salary: null,
  descriptionText: "", descriptionHtmlRaw: null, trust: { score: 0.9, flags: [] },
});

test("caps: a 1 MiB line of non-ASCII text is measured in bytes and shrunk under the cap", () => {
  // 120000 UTF-16 units of 3-byte characters in HTML, 12000 of 4-byte astral characters in text.
  const job = { ...baseJob(), descriptionHtmlRaw: "€".repeat(120000), descriptionText: "😀".repeat(6000) };
  const line = { type: "job", source_id: 1, job };
  const raw = serialize(line);
  assert.ok(lineBytes(raw) < MAX_LINE_BYTES, "within-cap line stays untouched");
  // Force an oversize line: a pathological title cannot exist (capped upstream) so inflate html past the cap.
  const huge = { ...line, job: { ...job, descriptionHtmlRaw: "€".repeat(500000) } };
  const fitted = fitJobLine(huge);
  assert.ok(fitted, "shrunk, not dropped");
  assert.ok(lineBytes(fitted) <= MAX_LINE_BYTES);
  assert.ok(fitted.endsWith("\n") && fitted.indexOf("\n") === fitted.length - 1);
  const parsed = JSON.parse(fitted);
  assert.deepEqual(validateLine(JSON.parse(JSON.stringify(parsed))).filter((e) => !e.includes("longer than")), []);
});

test("caps: a line that cannot fit even after shrinking is dropped (null), never emitted oversize", () => {
  const job = { ...baseJob(), title: "x", company: "y", locations: Array(20).fill("€".repeat(100000)) };
  assert.equal(fitJobLine({ type: "job", source_id: 1, job }), null);
});

test("worst case escaped control characters at every cap stay under 1 MiB", () => {
  const job = { ...baseJob(), title: "\u0001".repeat(300), company: "\u0001".repeat(200), location: "\u0001".repeat(200),
    descriptionText: "\u0001".repeat(12000), descriptionHtmlRaw: "\u0001".repeat(120000), requisitionId: "\u0001".repeat(100) };
  const text = serialize({ type: "job", source_id: 1, job });
  assert.ok(lineBytes(text) < MAX_LINE_BYTES);
});

test("line breaking characters are escaped so naive readers never split a record", () => {
  const text = serialize({ type: "job", source_id: 1, job: { ...baseJob(), descriptionText: "a\u2028b\u2029c\u0085d\ne\u000bf" } });
  assert.equal(text.split("\n").length, 2);
  assert.doesNotMatch(text.slice(0, -1), /[\u2028\u2029\u0085\u000b]/);
  assert.equal(JSON.parse(text).job.descriptionText, "a\u2028b\u2029c\u0085d\ne\u000bf");
});

test("truncation never splits a surrogate pair and lone surrogates are removed", () => {
  assert.equal(truncateUnits("a😀b", 2), "a");
  assert.equal(truncateUnits("a😀b", 3), "a😀");
  assert.equal(dropLoneSurrogates("a\uD800b\uDC00c"), "abc");
  assert.equal(truncateUnits("\uD83Dabc", 10), "abc");
});

test("python-compatible: the escaped output decodes to the same text (round trip)", () => {
  const original = "Zürich → Dubai 日本語 😀";
  assert.equal(JSON.parse(serialize({ t: original })).t, original);
  assert.ok(validate({ source_id: 1 }, { type: "object", required: ["source_id"] }).length === 0);
});
