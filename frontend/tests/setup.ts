import "@testing-library/jest-dom/vitest";
import { cleanup, configure } from "@testing-library/react";
import { afterAll, afterEach, beforeAll } from "vitest";
import { server } from "@/mocks/server";
import { resetMockState } from "@/mocks/state";

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver ??= ResizeObserverStub;
window.matchMedia ??= ((query: string) => ({
  matches: false,
  media: query,
  onchange: null,
  addEventListener() {},
  removeEventListener() {},
  addListener() {},
  removeListener() {},
  dispatchEvent: () => false,
})) as typeof window.matchMedia;
HTMLCanvasElement.prototype.getContext = (() => null) as typeof HTMLCanvasElement.prototype.getContext;
Element.prototype.scrollIntoView ??= () => {};
Element.prototype.hasPointerCapture ??= () => false;
Element.prototype.releasePointerCapture ??= () => {};

// Vitest cannot read the bytes of a jsdom Blob, so an upload is sent as the list of its file names.
const uploadNames = (body: FormData): string => [...body.entries()].map(([field, value]) => `${field}=${value instanceof File ? value.name : value}`).join("&");

beforeAll(() => {
  server.listen({ onUnhandledFrame: "error" });
  const mocked = globalThis.fetch; // MSW installs its own fetch in listen()
  globalThis.fetch = ((input: RequestInfo | URL, init?: RequestInit) =>
    mocked(input, init?.body instanceof FormData ? { ...init, body: uploadNames(init.body) } : init)) as typeof fetch;
});
afterEach(() => {
  cleanup();
  server.resetHandlers();
  resetMockState();
  window.localStorage.clear();
});
afterAll(() => server.close());

// Node's fetch needs absolute URLs; the app calls relative /api paths like it does in the browser.
const nativeFetch = globalThis.fetch.bind(globalThis);
globalThis.fetch = ((input: RequestInfo | URL, init?: RequestInit) =>
  nativeFetch(typeof input === "string" && input.startsWith("/") ? new URL(input, window.location.origin) : input, init)) as typeof fetch;
configure({ asyncUtilTimeout: 5000 });
