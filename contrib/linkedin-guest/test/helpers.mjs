import { readFileSync } from "node:fs";

export const fixture = (name) => readFileSync(new URL(`./fixtures/${name}`, import.meta.url), "utf8");

export class FakeResponse {
  constructor(status, body = "", headers = {}) {
    this.status = status;
    this.text = body;
    this.headers = { get: (name) => headers[name.toLowerCase()] ?? null };
  }
  /** A real ReadableStream in 64 KB chunks, like fetch's response.body. */
  get body() {
    const bytes = new TextEncoder().encode(this.text);
    let offset = 0;
    return new ReadableStream({
      pull(controller) {
        if (offset >= bytes.length) return controller.close();
        controller.enqueue(bytes.slice(offset, offset + 65536));
        offset += 65536;
      },
    });
  }
}

/** A fake LinkedIn plus a fake local app. Records every call; `script` maps a call index to a response. */
export function fakes({ linkedin = () => new FakeResponse(200, ""), app = (_url, _n, body) => new FakeResponse(Object.keys(body).length === 0 ? 422 : 201) } = {}) {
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
      const r = app(url, calls.app.length, JSON.parse(init.body));
      r.json = async () => (r.status === 201 ? { status: "queued", job_id: null } : {});
      return r;
    },
    pacer: { requests: 0, sleeps: [], async beforeRequest() { this.requests += 1; } },
    answer,
  };
}
