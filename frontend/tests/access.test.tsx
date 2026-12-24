import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "@/App";
import { clearUnauthorized, readAccessFragment } from "@/api/access";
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
});
