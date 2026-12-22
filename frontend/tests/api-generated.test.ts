import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { generate, OPENAPI_PATH, OUT_DIR, readOpenapi } from "../scripts/generate-api.mjs";

describe("generated API client", () => {
  const files = generate(readOpenapi(OPENAPI_PATH)) as Record<string, string>;

  it.each(["types.ts", "operations.ts"])("committed %s matches backend/contracts/openapi.json (run npm run generate)", (name) => {
    const committed = readFileSync(resolve(OUT_DIR, name), "utf8");
    expect(committed).toBe(files[name]);
  });

  it("covers every contract operation", () => {
    const openapi = readOpenapi(OPENAPI_PATH) as { paths: Record<string, Record<string, unknown>> };
    const count = Object.values(openapi.paths).reduce((n, item) => n + Object.keys(item).length, 0);
    const declared = (files["operations.ts"]!.match(/method: "/g) ?? []).length;
    expect(declared).toBe(count);
  });
});
