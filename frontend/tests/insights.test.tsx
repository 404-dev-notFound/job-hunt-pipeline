import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { funnelRows, scoreRows } from "@/features/insights/InsightsPage";
import { getMockState } from "@/mocks/state";
import { expectNoA11yViolations, renderApp } from "./helpers";

describe("Insights", () => {
  it("derives the funnel from jobs", () => {
    const rows = funnelRows(getMockState().jobs);
    expect(rows.map((r) => r.label)).toEqual(["Found", "Scored", "Worth a look", "Applied", "Interview", "Offer"]);
    expect(rows[0]!.value).toBe(getMockState().jobs.length);
    expect(rows[1]!.value).toBeLessThanOrEqual(rows[0]!.value);
    expect(scoreRows(getMockState().jobs).reduce((n, r) => n + r.value, 0)).toBe(rows[1]!.value);
  });

  it("gives every chart a text summary and a table view", async () => {
    renderApp("/insights");
    const funnel = (await screen.findByRole("heading", { name: "Pipeline funnel" })).closest("section")!;
    expect(within(funnel).getByRole("img")).toHaveAccessibleName(/jobs found/);
    await userEvent.click(within(funnel).getByRole("button", { name: "View as table" }));
    const table = within(funnel).getByRole("table", { name: "Pipeline funnel data" });
    expect(within(table).getAllByRole("row")).toHaveLength(7);
  });

  it("has no accessibility violations", async () => {
    const { container } = renderApp("/insights");
    await screen.findByRole("heading", { name: "Pipeline funnel" });
    await expectNoA11yViolations(container);
  });
});
