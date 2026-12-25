import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { pasteBody } from "@/features/job-detail/PasteDescription";
import { server } from "@/mocks/server";
import { getMockState } from "@/mocks/state";
import { expectNoA11yViolations, renderApp } from "./helpers";

const SUMMARY = "Needs description: the site does not allow automated reading. Not evaluated yet.";

function hold(jobId = "J-0042") {
  const state = getMockState();
  state.jobs = state.jobs.map((j) => (j.job_id === jobId ? { ...j, status: "Needs scoring", fit_summary: SUMMARY } : j));
  return state.jobs.find((j) => j.job_id === jobId)!;
}

describe("A job without a description", () => {
  it("is listed on the Jobs page with the reason, although its stage is hidden on the board", async () => {
    const job = hold();
    const { container } = renderApp("/jobs");
    expect(await screen.findByRole("heading", { name: "1 job needs a description" })).toBeInTheDocument();
    expect(screen.getByText(SUMMARY)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: `${job.role}, ${job.company}` })).toHaveAttribute("href", "/jobs/J-0042");
    await expectNoA11yViolations(container);
  });

  it("takes the pasted text and sends it with the job's own link", async () => {
    const job = hold();
    const sent: string[] = [];
    server.use(http.post("/api/paste", async ({ request }) => {
      sent.push(((await request.json()) as { text: string }).text);
      return HttpResponse.json({ status: "queued", inbox_id: 1 }, { status: 202 });
    }));
    renderApp("/jobs/J-0042");
    const box = await screen.findByRole("textbox", { name: "Job description" });
    expect(screen.queryByRole("heading", { name: "Gates" })).toBeNull();
    await userEvent.type(box, "Too short");
    await userEvent.click(screen.getByRole("button", { name: "Save description" }));
    expect(await screen.findByText(/Paste the whole job text/)).toBeInTheDocument();
    expect(sent).toEqual([]);
    await userEvent.clear(box);
    await userEvent.click(box);
    await userEvent.paste("You will build models. ".repeat(20));
    await userEvent.click(screen.getByRole("button", { name: "Save description" }));
    expect(await screen.findByText(/The next run reads this text/)).toBeInTheDocument();
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toContain(`Title: ${job.role}\nCompany: ${job.company}`);
    expect(sent[0]).toContain(`\n${job.url}\n`);
  });

  it("is not claimed for jobs that simply wait for their turn", async () => {
    renderApp("/jobs");
    await screen.findByRole("group", { name: "Pipeline board" });
    expect(screen.queryByText(/needs? a description/)).toBeNull();
  });

  it("puts labels and link before the text and leaves out what is unknown", () => {
    expect(pasteBody({ role: "Engineer", company: "Acme", location: null, url: null }, " text ")).toBe("Title: Engineer\nCompany: Acme\n\ntext");
  });
});
