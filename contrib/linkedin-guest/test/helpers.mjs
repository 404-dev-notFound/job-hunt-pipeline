import { readFileSync } from "node:fs";

export const fixture = (name) => readFileSync(new URL(`./fixtures/${name}`, import.meta.url), "utf8");

export class FakeResponse {
  constructor(status, body = "", headers = {}) {
    this.status = status;
    this.body = body;
    this.headers = { get: (name) => headers[name.toLowerCase()] ?? null };
  }
  async arrayBuffer() {
    return new TextEncoder().encode(this.body).buffer;
  }
}

/** A fake LinkedIn plus a fake local app. Records every call; `script` maps a call index to a response. */
export function fakes({ linkedin = () => new FakeResponse(200, ""), app = () => new FakeResponse(201) } = {}) {
  const calls = { linkedin: [], app: [] };
  const answer = (response, body) => {
    const r = response;
    r.json = async () => body ?? {};
    return r;
  };
  return {
    calls,
    fetchFn: async (url, init) => {
      calls.linkedin.push({ url, init });
      return linkedin(url, calls.linkedin.length);
    },
    appFetch: async (url, init) => {
      calls.app.push({ url, init, body: JSON.parse(init.body) });
      const r = app(url, calls.app.length);
      r.json = async () => (r.status === 201 ? { status: "queued", job_id: null } : {});
      return r;
    },
    pacer: { requests: 0, sleeps: [], async beforeRequest() { this.requests += 1; } },
    answer,
  };
}
