import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import type { Source } from "@/api/generated/types";
import { applyFilters, canReEnable, countStates, facetOptions, idsToSwitch, NO_FILTERS, sourceState, stateHint } from "@/features/sources/state";
import { server } from "@/mocks/server";
import { getMockState } from "@/mocks/state";
import { expectNoA11yViolations, renderApp } from "./helpers";

const READ = "2026-12-25T10:00:00Z";
const make = (id: number, over: Partial<Source> = {}): Source => ({
  id, name: `Company ${id}`, kind: "ats_api", scope: "seed", provider: "lever", region: "uae", sector: "finance", enabled: true, scrape_status: "reachable", last_ok_at: READ, fail_count: 0, ...over,
});

describe("the state of a source in plain words", () => {
  it.each([
    ["working", {}],
    ["working", { scrape_status: "partial" }],
    ["empty", { scrape_status: "empty" }],
    ["empty", { scrape_status: "unverified_zero" }],
    // The shipped list says "reachable" for companies this app has never read.
    ["not_scanned", { last_ok_at: null }],
    ["not_scanned", { scrape_status: null, last_ok_at: null }],
    ["not_scanned", { scrape_status: "network", fail_count: 0 }],
    ["failing", { scrape_status: "timeout", fail_count: 2 }],
    ["failing", { scrape_status: "rate_limited" }],
    ["turned_off", { scrape_status: "auth", enabled: false, auto_disabled: true, fail_count: 5 }],
    ["robots", { scrape_status: "robots_disallowed", enabled: false, auto_disabled: true, fail_count: 5 }],
    ["gone", { scrape_status: "slug_gone", fail_count: 1 }],
    ["no_adapter", { provider: null, enabled: false }],
    ["no_adapter", { provider: null, enabled: false, status_reason: "stale_listings" }],
    ["no_adapter", { enabled: false, scrape_status: null, status_reason: "js_rendered" }],
    ["not_scanned", { scrape_status: null, status_reason: "js_rendered", last_ok_at: null }],
    ["robots", { provider: null, enabled: false, scrape_status: null, status_reason: "robots_disallowed" }],
    ["gone", { provider: null, enabled: false, scrape_status: null, status_reason: "page_gone" }],
    ["working", { status_reason: "no_recent_postings" }],
    ["off", { enabled: false }],
  ] as Array<[string, Partial<Source>]>)("%s for %o", (state, over) => {
    const source = make(1, over);
    expect(sourceState(source)).toBe(state);
    expect(stateHint(source, sourceState(source)) ?? "").not.toMatch(/_|null|undefined/);
  });

  it("uses the reason and the next try the app has stored", () => {
    const hint = (over: Partial<Source>) => { const s = make(1, over); return stateHint(s, sourceState(s)); };
    expect(hint({ status_reason: "no_recent_postings" })).toMatch(/none was posted recently/);
    expect(hint({ scrape_status: "network", fail_count: 6, status_reason: "retry_scheduled", next_retry_at: "2026-12-27T06:00:00Z" })).toBe("The site could not be reached. The app tries again after 27 Dec 06:00 UTC.");
    expect(hint({ provider: null, enabled: false, status_reason: "bot_protection" })).toMatch(/turns automated visitors away/);
    expect(hint({ enabled: false, status_reason: "no_local_openings" })).toMatch(/no openings in your region/);
  });

  it("offers another try only for what the app turned off and robots.txt allows", () => {
    const off = { enabled: false, auto_disabled: true, fail_count: 5 };
    expect([make(1, { ...off, scrape_status: "auth" }), make(2, { ...off, scrape_status: "slug_gone" }), make(3, { ...off, scrape_status: "robots_disallowed" }), make(4, { enabled: false })].filter(canReEnable).map((s) => s.id)).toEqual([1, 2]);
  });

  it("counts, filters and groups", () => {
    const list = [make(1), make(2, { sector: "telecom-tech" }), make(3, { provider: null, enabled: false, name: "Zeta Bank" }), make(4, { scope: "custom", region: null })];
    expect(countStates(list)).toEqual([["working", 3], ["no_adapter", 1]]);
    expect(facetOptions(list, "sector")).toEqual([{ value: "finance", name: "Finance", count: 3 }, { value: "telecom-tech", name: "Telecom tech", count: 1 }]);
    expect(facetOptions(list, "region").map((o) => o.name)).toEqual(["Added by you", "United Arab Emirates"]);
    const ids = (over: object) => applyFilters(list, { ...NO_FILTERS, ...over }).map((s) => s.id);
    expect(ids({ query: " zeta" })).toEqual([3]);
    expect(ids({ query: "telecom tech" })).toEqual([2]);
    expect(ids({ state: "no_adapter" })).toEqual([3]);
    expect(ids({ provider: "none" })).toEqual([3]);
    expect(ids({ region: "custom" })).toEqual([4]);
  });

  it("switches only rows that change, and never turns on what cannot be scanned", () => {
    const off = { enabled: false };
    const list = [make(1), make(2, off), make(3, { ...off, provider: null }), make(4, { ...off, scrape_status: "robots_disallowed" }), make(5, { ...off, scrape_status: "slug_gone" }), make(6, { ...off, auto_disabled: true, fail_count: 5 })];
    expect(idsToSwitch(list, true)).toEqual([2, 6]);
    expect(idsToSwitch(list, false)).toEqual([1]);
  });
});

describe("Settings: job sources", () => {
  const seed = () => {
    getMockState().sources = [
      make(1),
      make(2, { enabled: false }),
      make(3, { enabled: false, auto_disabled: true, scrape_status: "auth", fail_count: 5 }),
      make(4, { enabled: false, provider: null, sector: "government", careers_url: "https://jobs.example.com/four" }),
      make(5, { enabled: false, auto_disabled: true, scrape_status: "robots_disallowed", fail_count: 5 }),
      make(6, { scrape_status: "empty", sector: "government" }),
    ];
  };
  const open = async () => {
    seed();
    const view = renderApp("/settings");
    await userEvent.click(await screen.findByRole("tab", { name: "Sources" }));
    await screen.findByTestId("selected-count");
    return view;
  };
  const enabled = () => getMockState().sources.filter((s) => s.enabled).map((s) => s.id);
  const button = (name: string | RegExp) => screen.getByRole("button", { name });
  const choose = async (label: string, option: RegExp) => {
    await userEvent.click(screen.getByRole("combobox", { name: new RegExp(`^${label}`) }));
    await userEvent.click(await screen.findByRole("option", { name: option }));
  };

  it("sums up the list, explains each company and links its careers page", async () => {
    const { container } = await open();
    expect(screen.getByTestId("selected-count")).toHaveTextContent("2 of 6 selected");
    expect(screen.getByTestId("source-summary")).toHaveTextContent("1 working, 1 returned no postings, 1 turned off after failures, 1 blocked by the site's robots.txt, 1 cannot be scanned automatically, 1 switched off.");
    expect(screen.getByText(/has no reader for this site/)).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "Company 4" })).toBeDisabled();
    expect(screen.getByRole("link", { name: "Open the careers page of Company 4 in a new tab" })).toHaveAttribute("href", "https://jobs.example.com/four");
    await expectNoA11yViolations(container);
  });

  it("selects all, selects none and undoes", async () => {
    await open();
    await userEvent.click(button("Select all"));
    await waitFor(() => expect(enabled()).toEqual([1, 2, 3, 6]));
    expect(await screen.findByText(/2 cannot be scanned and stay off\. 2 companies turned on\./)).toBeInTheDocument();
    await waitFor(() => expect(button("Select none")).toBeEnabled());
    await userEvent.click(button("Select none"));
    await waitFor(() => expect(enabled()).toEqual([]));
    await waitFor(() => expect(screen.getByTestId("selected-count")).toHaveTextContent("0 of 6 selected"));
    await userEvent.click(button("Undo"));
    await waitFor(() => expect(enabled()).toEqual([1, 2, 3, 6]));
  });

  it("switches one group only", async () => {
    await open();
    await choose("Sector", /Government \(2\)/);
    expect(within(screen.getByRole("list", { name: "Companies" })).getAllByRole("listitem")).toHaveLength(2);
    await userEvent.click(button("Deselect these (1)"));
    await waitFor(() => expect(enabled()).toEqual([1]));
    await userEvent.click(button("Clear filters"));
    await choose("Status", /^Off \(2\)/);
    await userEvent.click(button("Select these (2)"));
    await waitFor(() => expect(enabled()).toEqual([1, 2, 6]));
  });

  it("re-enables what the app turned off, not what the user turned off or the site forbids", async () => {
    await open();
    await userEvent.click(button("Re-enable all 1"));
    await waitFor(() => expect(enabled()).toEqual([1, 3, 6]));
  });

  it("re-enables a single company", async () => {
    await open();
    await userEvent.click(button("Re-enable Company 3"));
    await waitFor(() => expect(enabled()).toEqual([1, 3, 6]));
  });

  it("says so when a change is not saved", async () => {
    await open();
    server.use(http.patch("/api/sources", () => HttpResponse.json({ detail: "x" }, { status: 500 })));
    await userEvent.click(button("Select none"));
    expect((await screen.findAllByText(/The app had a problem/)).length).toBeGreaterThan(0);
    expect(screen.getByTestId("selected-count")).toHaveTextContent("2 of 6 selected");
  });
});
