import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "@/App";
import { clearUnauthorized, exchangeAccessFragment, readAccessFragment } from "@/api/access";
import { MOCK_ACCESS_TOKEN } from "@/mocks/handlers";
import { server } from "@/mocks/server";
import { getMockState } from "@/mocks/state";
import { expectNoA11yViolations, renderApp } from "./helpers";

afterEach(() => {
  clearUnauthorized();
  window.history.replaceState(null, "", "/");
});

describe("access token session", () => {
  it("parses the fragment and ignores router hashes and short tokens", () => {
    expect(readAccessFragment(`#access=${MOCK_ACCESS_TOKEN}`)).toBe(MOCK_ACCESS_TOKEN);
    expect(readAccessFragment("#/jobs")).toBeNull();
    expect(readAccessFragment("#access=short")).toBeNull();
    expect(readAccessFragment("")).toBeNull();
  });

  it("exchanges #access for a session and strips the fragment from the URL", async () => {
    window.history.replaceState(null, "", `/#access=${MOCK_ACCESS_TOKEN}`);
    renderApp("/");
    await screen.findByRole("heading", { level: 1 });
    expect(getMockState().sessionOpen).toBe(true);
    expect(window.location.hash).not.toContain("access");
    expect(window.location.href).not.toContain(MOCK_ACCESS_TOKEN);
    expect(window.localStorage.length).toBe(0);
    expect(JSON.stringify(Object.entries(window.sessionStorage))).not.toContain(MOCK_ACCESS_TOKEN);
  });

  it("opens the app, not a missing page, from the login link with the real hash router", async () => {
    window.history.replaceState(null, "", `/#access=${MOCK_ACCESS_TOKEN}`);
    render(<App />);
    expect(await screen.findByRole("heading", { level: 1 })).not.toHaveTextContent("Page not found");
    expect(window.location.hash).toBe("#/");
  });

  it("shows the login screen when the link is rejected", async () => {
    window.history.replaceState(null, "", "/#access=wrong-token-0123456789");
    const { container } = renderApp("/");
    expect(await screen.findByRole("heading", { name: "Open the login link" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(/not accepted/);
    expect(screen.getByText("docker compose exec api python -m jhp.access_main")).toBeInTheDocument();
    expect(window.location.href).not.toContain("wrong-token");
    await expectNoA11yViolations(container);
  });

  it("shows the login screen on any 401 from the API", async () => {
    server.use(http.get("/api/jobs", () => HttpResponse.json({ detail: "access token required" }, { status: 401 })));
    renderApp("/");
    expect(await screen.findByRole("heading", { name: "Open the login link" })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: /try again/ })).toBeInTheDocument());
    await userEvent.tab();
  });

  it("signs in from a login link opened while the app is already running, and clears the token from the address", async () => {
    render(<App />);
    expect(await screen.findByRole("heading", { level: 1 })).toBeInTheDocument();
    expect(getMockState().sessionOpen).toBe(false);
    // The same tab is pointed at a login link: only the fragment changes, so the page is not reloaded.
    window.location.hash = `#access=${MOCK_ACCESS_TOKEN}`;
    await waitFor(() => expect(getMockState().sessionOpen).toBe(true));
    await waitFor(() => expect(window.location.href).not.toContain(MOCK_ACCESS_TOKEN));
    expect(window.location.hash).toBe("#/");
    expect(await screen.findByRole("heading", { level: 1 })).not.toHaveTextContent("Page not found");
    expect(screen.queryByRole("heading", { name: "Open the login link" })).not.toBeInTheDocument();
  });

  it("recovers from a rejected link when a good one is opened in the same tab", async () => {
    window.history.replaceState(null, "", "/#access=wrong-token-0123456789");
    render(<App />);
    expect(await screen.findByRole("heading", { name: "Open the login link" })).toBeInTheDocument();
    window.location.hash = `#access=${MOCK_ACCESS_TOKEN}`;
    await waitFor(() => expect(getMockState().sessionOpen).toBe(true));
    expect(await screen.findByRole("heading", { level: 1 })).not.toHaveTextContent("Open the login link");
    expect(window.location.href).not.toContain(MOCK_ACCESS_TOKEN);
  });

  it("removes the token by replacing the history entry, never by adding one", async () => {
    window.history.replaceState(null, "", `/#access=${MOCK_ACCESS_TOKEN}`);
    const entries = window.history.length;
    await exchangeAccessFragment();
    expect(window.location.href).not.toContain(MOCK_ACCESS_TOKEN);
    expect(window.history.length).toBe(entries);
  });

  it("stops listening for login links once the app is closed", async () => {
    const added = vi.spyOn(window, "addEventListener");
    const removed = vi.spyOn(window, "removeEventListener");
    const { unmount } = render(<App />);
    expect(await screen.findByRole("heading", { level: 1 })).toBeInTheDocument();
    const listeners = added.mock.calls.filter(([type]) => type === "hashchange").map(([, fn]) => fn);
    expect(listeners.length).toBeGreaterThan(0);
    unmount();
    for (const fn of listeners) expect(removed.mock.calls.some(([type, gone]) => type === "hashchange" && gone === fn)).toBe(true);
    vi.restoreAllMocks();
  });
});
