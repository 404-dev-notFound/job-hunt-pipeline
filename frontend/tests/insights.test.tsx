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

const SECTIONS = ["Pipeline funnel", "Fit score distribution", "New postings per run"];

describe("Insights chart toggle (regression: the funnel spilled over the cards below it)", () => {
  async function cardFor(title: string) {
    return (await screen.findByRole("heading", { name: title })).closest("section")!;
  }

  it.each(SECTIONS)("%s: the table and the chart replace each other in one box", async (title) => {
    renderApp("/insights");
    const card = await cardFor(title);
    const toTable = within(card).getByRole("button", { name: "View as table" });
    expect(await within(card).findByRole("img")).toBeInTheDocument();
    expect(within(card).queryByRole("table")).toBeNull();

    await userEvent.click(toTable);
    const table = within(card).getByRole("table");
    expect(within(card).queryByRole("img")).toBeNull();

    // The toggle controls the one box that holds either view; focus stays on it.
    const toChart = within(card).getByRole("button", { name: "View as chart" });
    expect(toChart).toBe(toTable);
    expect(toChart).toHaveFocus();
    const body = document.getElementById(toChart.getAttribute("aria-controls")!)!;
    expect(body).toContainElement(table);

    await userEvent.click(toChart);
    expect(within(card).queryByRole("table")).toBeNull();
    expect(await within(card).findByRole("img")).toBeInTheDocument();
    expect(body).toContainElement(within(card).getByRole("img"));
    expect(toChart).toHaveFocus();
    expect(toChart).toHaveAttribute("aria-pressed", "false");
  });

  it.each(SECTIONS)("%s: the box is a positioning context and nothing in it is taken out of flow", async (title) => {
    renderApp("/insights");
    const card = await cardFor(title);
    const img = await within(card).findByRole("img");
    const body = img.closest("[data-chart-card-body]") as HTMLElement;
    expect(body).not.toBeNull();
    expect(body.classList.contains("relative")).toBe(true);
    expect(body.classList.contains("absolute")).toBe(false);
    expect(img.classList.contains("absolute")).toBe(false);
    // Same height as the table view, so toggling does not move the cards below.
    const rows = body.style.minHeight;
    await userEvent.click(within(card).getByRole("button", { name: "View as table" }));
    expect(within(card).getByRole("table").closest("[data-chart-card-body]")!.getAttribute("style")).toContain(rows);
    expect(rows).toMatch(/rem$/);
  });

  it("the funnel fills a box that owns the height instead of keeping its 2.2:1 aspect ratio", async () => {
    renderApp("/insights");
    const card = await cardFor("Pipeline funnel");
    const img = await within(card).findByRole("img");
    const box = img.querySelector("[data-chart-box=funnel]") as HTMLElement;
    expect(box).not.toBeNull();
    for (const cls of ["relative", "h-56", "overflow-hidden"]) expect(box.classList.contains(cls)).toBe(true);
    const chart = box.firstElementChild as HTMLElement;
    expect(chart.style.aspectRatio).toBe("auto");
    expect(chart.style.height).toBe("100%");
  });

  it.each(["chart", "table"])("has no accessibility violations with every section as a %s", async (view) => {
    const { container } = renderApp("/insights");
    await within(await cardFor("Pipeline funnel")).findByRole("img");
    if (view === "table") {
      for (const title of SECTIONS) await userEvent.click(within(await cardFor(title)).getByRole("button", { name: "View as table" }));
      expect(screen.getAllByRole("table")).toHaveLength(SECTIONS.length);
    } else {
      expect(screen.getAllByRole("img")).toHaveLength(SECTIONS.length);
    }
    await expectNoA11yViolations(container);
  });
});
