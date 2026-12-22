// Golden ingest bodies: what the extension sends for each saved fictional page. backend/tests/integrations/
// test_extension_contract.py validates the same files against contracts.models.IngestPosting (the server's schema).
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdirSync, readFileSync, writeFileSync, existsSync } from "node:fs";
import { captureCurrentPage } from "../src/capture.js";
import { depsFor } from "./helpers.mjs";

const CASES = [
  ["linkedin_jsonld", "linkedin_jsonld.html", "https://www.linkedin.com/jobs/view/4100000001/?trackingId=abc"],
  ["linkedin_selectors", "linkedin_selectors.html", "https://www.linkedin.com/jobs/view/data-scientist-at-globex-4100000002"],
  ["indeed_selectors", "indeed_selectors.html", "https://ae.indeed.com/viewjob?jk=0123456789abcdef&from=serp"],
  ["wellfound_jsonld", "wellfound_jsonld.html", "https://wellfound.com/jobs/3300001-founding-ml-engineer"],
  ["hiringcafe_og", "hiringcafe_og.html", "https://hiring.cafe/viewjob/aB3dE5fG7hJ9"],
];
const GOLDEN = new URL("./golden/", import.meta.url);

for (const [name, file, url] of CASES) {
  test(`golden body for ${name}`, async () => {
    const { deps, calls } = depsFor(file, url);
    await captureCurrentPage(deps);
    const body = JSON.parse(calls[0].init.body);
    const path = new URL(`${name}.json`, GOLDEN);
    if (process.env.UPDATE_GOLDEN === "1" || !existsSync(path)) {
      mkdirSync(GOLDEN, { recursive: true });
      writeFileSync(path, JSON.stringify(body, null, 2) + "\n");
    }
    assert.deepEqual(body, JSON.parse(readFileSync(path, "utf8")));
  });
}

test("golden wall event", async () => {
  const { deps, calls } = depsFor("login_wall.html", "https://www.linkedin.com/authwall?trk=x");
  await captureCurrentPage(deps);
  const event = JSON.parse(calls[0].init.body);
  const path = new URL("event_login_wall.json", GOLDEN);
  if (process.env.UPDATE_GOLDEN === "1" || !existsSync(path)) {
    mkdirSync(GOLDEN, { recursive: true });
    writeFileSync(path, JSON.stringify(event, null, 2) + "\n");
  }
  assert.deepEqual(event, JSON.parse(readFileSync(path, "utf8")));
});
