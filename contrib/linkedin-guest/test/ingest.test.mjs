import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { buildBody } from "../src/ingest.js";
import { parseJobDetail, stripInvisible } from "../src/parse.js";
import { fixture } from "./helpers.mjs";

const GOLDEN = new URL("./golden/", import.meta.url);

test("golden contrib body (validated against the server schema by backend/tests/integrations/test_contrib.py)", () => {
  const job = stripInvisible(parseJobDetail(fixture("detail.html"), "4100000001"));
  const body = buildBody(job, { now: () => "2026-12-09T10:21:00.000Z", newId: () => "0b6f1a52-8a0e-4f1e-b2a7-6c4d2e9f3a11" });
  const path = new URL("guest_cli_body.json", GOLDEN);
  if (process.env.UPDATE_GOLDEN === "1" || !existsSync(path)) {
    mkdirSync(GOLDEN, { recursive: true });
    writeFileSync(path, JSON.stringify(body, null, 2) + "\n");
  }
  assert.deepEqual(body, JSON.parse(readFileSync(path, "utf8")));
  assert.equal(body.capture.method, "guest_cli");
  assert.equal(body.employment_type, "full_time");
  assert.ok(!/<[a-z/]/i.test(body.description_text));
});

test("hostile text is defanged to plain data", () => {
  const body = buildBody({ id: "4100000009", title: "<b>Role</b>\u200b", company: "=Evil", description: "<script>x()</script> ok", location: null });
  assert.ok(!body.title.includes("<") && !body.title.includes("\u200b"));
  assert.ok(!body.description_text.includes("<script"));
});
