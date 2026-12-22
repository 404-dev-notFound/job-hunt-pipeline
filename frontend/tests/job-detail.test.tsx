import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { getMockState } from "@/mocks/state";
import { expectNoA11yViolations, renderApp } from "./helpers";

describe("Job detail", () => {
  it("explains the fit with gates and quoted evidence", async () => {
    renderApp("/jobs/J-0042");
    expect(await screen.findByRole("heading", { name: "Fit explanation" })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Gates" })).toBeInTheDocument();
    expect(screen.getByText(/Visa sponsorship not mentioned/)).toBeInTheDocument();
    expect(screen.getAllByText(/Python, PyTorch, SQL/).length).toBeGreaterThan(0);
  });

  it("keeps Open application disabled until the documents are reviewed", async () => {
    renderApp("/jobs/J-0043");
    const open = await screen.findByRole("button", { name: "Open application" });
    expect(open).toBeDisabled();
    await userEvent.click(await screen.findByRole("button", { name: "I have reviewed the documents" }));
    const link = await screen.findByRole("link", { name: /Open application/ });
    expect(link).toHaveAttribute("href", "https://jobs.example.com/1/apply");
    expect(link).toHaveAttribute("rel", expect.stringContaining("noopener"));
  });

  it("blocks the review gate while the CV has blocked claims", async () => {
    renderApp("/jobs/J-0042");
    expect(await screen.findByRole("alert")).toHaveTextContent(/blocked claim/);
    expect(screen.getByRole("button", { name: "I have reviewed the documents" })).toBeDisabled();
  });

  it("shows hostile draft text as plain text, never as markup", async () => {
    const { container } = renderApp("/jobs/J-0042");
    await userEvent.click(await screen.findByRole("button", { name: /Preview Outreach draft/ }));
    const pre = await screen.findByLabelText("Outreach draft text");
    expect(pre.textContent).toContain("<script>alert('posting text stays text')</script>");
    expect(container.querySelector("script")).toBeNull();
  });

  it("records the application only when the user says so", async () => {
    renderApp("/jobs/J-0042");
    await userEvent.click(await screen.findByRole("button", { name: "I applied, record it" }));
    await waitFor(() => expect(getMockState().jobs.find((j) => j.job_id === "J-0042")?.status).toBe("Applied"));
  });

  it("lists documents with download links", async () => {
    renderApp("/jobs/J-0042");
    const docs = await screen.findByRole("heading", { name: /Documents/ });
    const card = docs.closest("section")!;
    await within(card).findAllByText("Tailored CV (PDF)");
    expect(within(card).getAllByRole("link", { name: /Download/ })[0]).toHaveAttribute("href", expect.stringMatching(/^\/api\/documents\/\d+\/download$/));
  });

  it("has no accessibility violations", async () => {
    const { container } = renderApp("/jobs/J-0042");
    await screen.findByRole("heading", { name: "Gates" });
    await screen.findAllByText("Tailored CV (PDF)");
    await expectNoA11yViolations(container);
  });
});
