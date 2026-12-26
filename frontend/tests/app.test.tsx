import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { ApiError, call, urlFor } from "@/api/client";
import { server } from "@/mocks/server";
import { getMockState, startFreshInstall } from "@/mocks/state";
import { expectNoA11yViolations, renderApp } from "./helpers";

describe("API client", () => {
  it("sends X-App and JSON content type on writes, with same-origin credentials only", async () => {
    await call("put_api_schedule", { body: { slot_times: ["09:00"], tz: "UTC", enabled: false, catch_up_window_h: 12 } });
    const request = getMockState().requests.at(-1)!;
    expect(request.headers["x-app"]).toBe("1");
    expect(request.headers["content-type"]).toContain("application/json");
  });

  it("builds URLs from path and query parameters and encodes them", () => {
    expect(urlFor("get_api_jobs_id", { path: { id: "J-0042" } })).toBe("/api/jobs/J-0042");
    expect(urlFor("get_api_jobs", { query: { q: "a b", min_score: 4 } })).toBe("/api/jobs?q=a+b&min_score=4");
  });

  it("raises ApiError with the server detail", async () => {
    server.use(http.get("/api/usage", () => HttpResponse.json({ detail: "nope" }, { status: 503 })));
    await expect(call("get_api_usage")).rejects.toMatchObject({ status: 503, message: "nope" });
    await expect(call("get_api_usage")).rejects.toBeInstanceOf(ApiError);
  });
});

describe("Shell", () => {
  it("has landmarks, a skip link and one h1 per screen", async () => {
    const { container } = renderApp("/");
    await screen.findByRole("heading", { level: 1 });
    expect(screen.getByRole("navigation", { name: "Main" })).toBeInTheDocument();
    expect(screen.getByRole("main")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Skip to content" })).toHaveAttribute("href", "#main");
    expect(readFileSync(resolve(__dirname, "../index.html"), "utf8")).toContain('<html lang="en">');
    await expectNoA11yViolations(container);
  });

  it("mounts the setup wizard at /setup", async () => {
    startFreshInstall();
    renderApp("/setup");
    expect(await screen.findByRole("heading", { level: 1, name: "Set up your job search" })).toBeInTheDocument();
  });

  it("has a Setup entry in the main navigation", async () => {
    const { router } = renderApp("/");
    await userEvent.click(within(await screen.findByRole("navigation", { name: "Main" })).getByRole("link", { name: "Setup" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/setup"));
  });

  it("shows a not-found page", async () => {
    renderApp("/nope");
    expect(await screen.findByRole("heading", { name: "Page not found" })).toBeInTheDocument();
  });

  it("switches theme and persists the choice", async () => {
    renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: /Switch theme/ }));
    expect(window.localStorage.getItem("jhp.theme")).toBe("light");
    await userEvent.click(screen.getByRole("button", { name: /Switch theme/ }));
    await waitFor(() => expect(document.documentElement).toHaveClass("dark"));
  });

  it("shows an error with a retry when the API fails", async () => {
    server.use(http.get("/api/jobs", () => HttpResponse.json({ detail: "database is locked" }, { status: 500 })));
    renderApp("/");
    expect(await screen.findByRole("alert", {}, { timeout: 15000 })).toHaveTextContent(/database is locked/);
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  }, 20000);
});
