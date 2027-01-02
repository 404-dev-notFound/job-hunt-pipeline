import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import type { RunDetail } from "@/api/generated/types";
import { formatDuration, groupOf, sourceNote } from "@/features/activity/labels";
import { fixtures } from "@/mocks/fixtures";
import { server } from "@/mocks/server";
import { getMockState } from "@/mocks/state";
import { expectNoA11yViolations, renderApp } from "./helpers";

const serve = (...answers: Array<Partial<RunDetail>>) => {
  let at = 0;
  server.use(http.get("/api/runs/:id", () => HttpResponse.json({ ...fixtures.runDetail, ...answers[Math.min(at++, answers.length - 1)] })));
};

describe("Activity: list of runs", () => {
  it("is in the main navigation and lists each run with its state, trigger, duration and summary", async () => {
    const { container } = renderApp("/");
    await userEvent.click(await screen.findByRole("link", { name: "Activity" }));
    const list = await screen.findByRole("list", { name: "Runs" });
    const [first, second] = within(list).getAllByRole("listitem");
    expect(first).toHaveTextContent(/Run 12.*Done.*Schedule, 9 Dec 05:30 UTC, 11 min 8 s.*Read 120 postings from 2 sources/);
    expect(second).toHaveTextContent("Done, with problems");
    expect(within(first!).getByRole("link")).toHaveAttribute("href", "/activity/12");
    await expectNoA11yViolations(container);
  });

  it("starts a scan and opens its live page", async () => {
    const { router } = renderApp("/activity");
    await userEvent.click(await screen.findByRole("button", { name: "Run scan now" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/activity/22"));
    expect(await screen.findByRole("heading", { name: "Run 22" })).toBeInTheDocument();
    expect(screen.getByText("Waiting to start")).toBeInTheDocument();
    expect(screen.getByText("Nothing has started yet.")).toBeInTheDocument();
  });

  it("does not offer a second run while one is active", async () => {
    getMockState().runs = [{ ...fixtures.runSummary, status: "running" }];
    renderApp("/activity");
    expect(await screen.findByRole("button", { name: "A run is in progress" })).toBeDisabled();
  });

  it("explains an empty list and asks for older runs only when there may be some", async () => {
    getMockState().runs = [];
    const { unmount } = renderApp("/activity");
    expect(await screen.findByRole("heading", { name: "No runs yet" })).toBeInTheDocument();
    unmount();
    getMockState().runs = Array.from({ length: 20 }, (_, i) => ({ ...fixtures.runSummary, id: 40 - i }));
    renderApp("/activity");
    await userEvent.click(await screen.findByRole("button", { name: "Show older runs" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Show older runs" })).not.toBeInTheDocument());
  });
});

describe("Activity: one run", () => {
  it("shows the summary, the stages, the filter reasons and the AI use", async () => {
    const { container } = renderApp("/activity/12");
    expect(await screen.findByText(fixtures.runDetail.summary)).toBeInTheDocument();
    const stages = within(screen.getByRole("list", { name: "Stages" })).getAllByRole("listitem");
    expect(stages[0]).toHaveTextContent(/Read job sources.*Done.*3 min 0 s.*3 of 3 sources/);
    expect(stages[2]).toHaveTextContent(/Partly done.*The AI provider took too long to answer.*3 of 4 jobs, 1 failed/);
    expect(screen.getByRole("heading", { name: "Why 31 postings were filtered out" })).toBeInTheDocument();
    expect(screen.getByText("Location").nextSibling).toHaveTextContent("20");
    expect(screen.getByText(/13 calls, 60,100 tokens, \$0\.31/)).toBeInTheDocument();
    await expectNoA11yViolations(container);
  });

  it("lists sources with problems first, and filters and searches them", async () => {
    renderApp("/activity/12");
    const table = await screen.findByRole("table", { name: "Sources in this run" });
    const names = () => within(screen.getByRole("table", { name: "Sources in this run" })).getAllByRole("row").slice(1).map((r) => r.firstChild?.textContent);
    expect(names()).toEqual(["Globex Example", "Initech Example", "Acme Example Ltd"]);
    expect(within(table).getByText(/Could not connect to the site/)).toHaveTextContent("(ENOTFOUND)");
    expect(within(table).getByText(/lists more postings than were read. Stopped at the page limit/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Partly read (1)" }));
    expect(names()).toEqual(["Initech Example"]);
    await userEvent.type(screen.getByLabelText("Search sources"), "acme");
    expect(screen.getByText("No source matches.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "All (3)" }));
    expect(names()).toEqual(["Acme Example Ltd"]);
  });

  it("follows a run while it works and says when it has ended", async () => {
    const scan = { ...fixtures.runDetail.stages![0]!, status: "running" as const, message: null };
    serve(
      { status: "running", active: true, summary: "Running now: read job sources.", duration_s: 5, stages: [scan], sources: fixtures.runDetail.sources!.slice(0, 1), sources_total: 3, reject_reasons: [] },
      { summary: "All finished." },
    );
    renderApp("/activity/12");
    expect(await screen.findByRole("progressbar", { name: "Read job sources: progress" })).toHaveAttribute("value", "1");
    expect(screen.getByText(/This page updates by itself/)).toBeInTheDocument();
    expect(await screen.findByText("All finished.", {}, { timeout: 4000 })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId("live-region")).toHaveTextContent("Run 12 has ended. All finished."));
    expect(screen.queryByText(/This page updates by itself/)).not.toBeInTheDocument();
  });

  it("says so when an older run has no details per source, reasons or AI calls", async () => {
    serve({ sources: [], sources_total: 0, reject_reasons: [], ai: {}, notes: "scan: 12 source(s) failed" });
    renderApp("/activity/12");
    expect(await screen.findByText(/no details per source for this run/)).toBeInTheDocument();
    expect(screen.getByText("No AI calls in this run.")).toBeInTheDocument();
    expect(screen.getByText("Notes: scan: 12 source(s) failed")).toBeInTheDocument();
  });

  it.each(["/activity/999", "/activity/abc"])("answers an address without a run (%s) with the not-found page", async (path) => {
    renderApp(path);
    expect(await screen.findByRole("heading", { name: /not found/i })).toBeInTheDocument();
  });
});

describe("Run scan now links to the run", () => {
  it("offers the live page in the notification and on Today", async () => {
    renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: /Run scan now/ }));
    expect(await screen.findByRole("link", { name: "Watch it live" })).toHaveAttribute("href", "#/activity/22");
    expect(screen.getByRole("link", { name: "See what it is doing" })).toHaveAttribute("href", "/activity/22");
  });

  it("points to Activity when a run is already in progress", async () => {
    server.use(http.post("/api/runs", () => HttpResponse.json({ detail: "a run is already queued or running" }, { status: 409 })));
    renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: /Run scan now/ }));
    expect(await screen.findByRole("link", { name: "Open Activity" })).toHaveAttribute("href", "#/activity");
  });
});

describe("Activity labels", () => {
  const source = fixtures.runDetail.sources![0]!;
  it("groups sources and explains them", () => {
    expect(groupOf({ ...source, status: "unverified_zero" })).toBe("empty");
    expect(groupOf({ ...source, status: "robots_disallowed" })).toBe("failed");
    expect(groupOf({ ...source, status: "timeout", truncated: true })).toBe("failed");
    expect(sourceNote(source)).toBe("");
    expect(sourceNote({ ...source, postings_recent: 0 })).toBe("No postings fell within this run's lookback window.");
    expect(sourceNote({ ...source, status: "blocked", truncated: true, truncation_reason: "response-too-large" })).toBe("The answer was too large to read.");
    expect(sourceNote({ ...source, status: "robots_disallowed" })).toMatch(/robots\.txt does not allow scanning/);
  });
  it("formats durations", () => {
    expect([null, 0, 59, 61, 3700].map(formatDuration)).toEqual(["", "0 s", "59 s", "1 min 1 s", "1 h 1 min"]);
  });
});
