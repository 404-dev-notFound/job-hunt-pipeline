import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { getMockState } from "@/mocks/state";
import { expectNoA11yViolations, renderApp } from "./helpers";

const column = (status: string) => document.querySelector<HTMLElement>(`section[data-status="${status}"]`)!;
const firstReady = () => getMockState().jobs.filter((j) => j.status === "Ready to review")[0]!;

describe("Jobs board", () => {
  it("queues a URL or posting text from the Jobs page", async () => {
    renderApp("/jobs");
    await userEvent.click(await screen.findByText("Import posting"));
    const input = screen.getByLabelText("Job URL or posting text");
    await userEvent.type(input, "https://jobs.example.com/analyst");
    await userEvent.click(screen.getByRole("button", { name: "Queue posting" }));
    expect(await screen.findByText(/Posting queued/)).toBeInTheDocument();
    expect(getMockState().requests.some((req) => req.method === "POST" && req.path === "/api/paste")).toBe(true);
  });

  it("renders a column per status with the cards of that status", async () => {
    renderApp("/jobs");
    await screen.findByRole("group", { name: "Pipeline board" });
    await waitFor(() => expect(within(column("Ready to review")).getAllByRole("listitem").length).toBeGreaterThan(0));
    for (const status of ["Ready to review", "Applied", "Interview", "Offer", "Rejected", "Skipped"]) expect(column(status)).toBeTruthy();
    expect(within(column("Ready to review")).getByText(/Managed by the pipeline/)).toBeInTheDocument();
  });

  it("moves a card with the Move to menu (the pointer alternative to dragging)", async () => {
    renderApp("/jobs");
    const job = firstReady();
    await screen.findByRole("group", { name: "Pipeline board" });
    const button = await screen.findByRole("button", { name: new RegExp(`Move ${job.role}, ${job.company} to`) });
    await userEvent.click(button);
    await userEvent.click(await screen.findByRole("menuitem", { name: "Applied" }));
    await waitFor(() => expect(getMockState().jobs.find((j) => j.job_id === job.job_id)?.status).toBe("Applied"));
    expect(await screen.findByTestId("live-region")).toHaveTextContent(/Moved .* to Applied/);
  });

  it("keyboard: Space picks up, arrows choose a column, Space drops, with announcements", async () => {
    renderApp("/jobs");
    const job = firstReady();
    const handle = await waitFor(() => {
      const el = document.querySelector<HTMLElement>(`[data-job-handle="${job.job_id}"]`);
      if (!el) throw new Error("card not rendered");
      return el;
    });
    handle.focus();
    const live = screen.getByTestId("live-region");
    await userEvent.keyboard(" ");
    await waitFor(() => expect(live).toHaveTextContent(/Picked up/));
    expect(handle).toHaveAttribute("aria-pressed", "true");
    await userEvent.keyboard("{ArrowRight}");
    await waitFor(() => expect(live).toHaveTextContent(/is over Applied/));
    await userEvent.keyboard(" ");
    await waitFor(() => expect(getMockState().jobs.find((j) => j.job_id === job.job_id)?.status).toBe("Applied"));
    await waitFor(() => expect(live).toHaveTextContent(/Moved .* to Applied/));
    // Focus returns to the moved card (WCAG 2.4.3).
    await waitFor(() => expect(document.activeElement).toHaveAttribute("data-job-handle", job.job_id));
  });

  it("keyboard: Escape cancels and leaves the card where it was", async () => {
    renderApp("/jobs");
    const job = firstReady();
    const handle = await waitFor(() => {
      const el = document.querySelector<HTMLElement>(`[data-job-handle="${job.job_id}"]`);
      if (!el) throw new Error("not yet");
      return el;
    });
    handle.focus();
    const live = screen.getByTestId("live-region");
    await userEvent.keyboard(" {ArrowRight}{Escape}");
    await waitFor(() => expect(live).toHaveTextContent(/Move cancelled/));
    expect(getMockState().jobs.find((j) => j.job_id === job.job_id)?.status).toBe("Ready to review");
    expect(handle).toHaveAttribute("aria-pressed", "false");
  });

  it("never offers system-managed statuses as move targets", async () => {
    renderApp("/jobs");
    const job = firstReady();
    await userEvent.click(await screen.findByRole("button", { name: new RegExp(`Move ${job.role}, ${job.company} to`) }));
    const items = (await screen.findAllByRole("menuitem")).map((i) => i.textContent);
    expect(items).toEqual(["Applied", "Interview", "Offer", "Rejected", "Skipped"]);
  });

  it("filters by search text and switches to the table view", async () => {
    renderApp("/jobs");
    await screen.findByRole("group", { name: "Pipeline board" });
    await userEvent.type(screen.getByRole("textbox", { name: "Search jobs" }), "Hooli");
    await waitFor(() => expect(within(column("Ready to review")).queryAllByText(/Initech/).length).toBe(0));
    await userEvent.click(screen.getByRole("button", { name: "Table" }));
    const table = await screen.findByRole("table", { name: "Jobs" });
    expect(within(table).getAllByRole("row").length).toBeGreaterThan(1);
  });

  it("has no accessibility violations (board and table)", async () => {
    const { container } = renderApp("/jobs");
    await screen.findByRole("group", { name: "Pipeline board" });
    await waitFor(() => expect(document.querySelector("[data-job-handle]")).toBeTruthy());
    await expectNoA11yViolations(container);
    await userEvent.click(screen.getByRole("button", { name: "Table" }));
    await screen.findByRole("table", { name: "Jobs" });
    await expectNoA11yViolations(container);
  });
});
