import { readFileSync } from "node:fs";
import { DOMParser, parseHTML } from "linkedom";

export const FIXED_NOW = "2026-12-09T10:21:00.000Z";

export function fixture(name) {
  return readFileSync(new URL(`./fixtures/${name}`, import.meta.url), "utf8");
}

/** deps for captureCurrentPage: `run` evaluates the injected function against a linkedom document, like Chrome would. */
export function depsFor(name, url, { token = "jhp_it_" + "A".repeat(43), fetchFn } = {}) {
  const calls = [];
  const { document } = parseHTML(fixture(name));
  return {
    calls,
    deps: {
      tab: { id: 7, url },
      token,
      run: async (_tabId, func, args) => {
        globalThis.document = document;
        globalThis.location = new URL(url);
        try {
          return func(...args);
        } finally {
          delete globalThis.document;
          delete globalThis.location;
        }
      },
      fetchFn: fetchFn ?? (async (target, init) => {
        calls.push({ target, init });
        return { status: 201, json: async () => ({ status: "queued", job_id: null }) };
      }),
      now: () => FIXED_NOW,
      newId: () => "0b6f1a52-8a0e-4f1e-b2a7-6c4d2e9f3a10",
      makeParser: () => new DOMParser(),
    },
  };
}
