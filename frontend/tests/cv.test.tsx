import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { CvChange, FactCard, GuardCheck } from "@/api/generated/types";
import { baseCvReason, guardStateOf } from "@/features/cv/Suggestions";
import { getMockState } from "@/mocks/state";
import { expectNoA11yViolations, renderApp } from "./helpers";

const hunk = (slot: string) => document.querySelector<HTMLElement>(`li[data-slot="${slot}"]`)!;

describe("fact-guard state", () => {
  const facts = [{ id: 3, kind: "skill", data: {}, status: "confirmed", provenance: "cv_quote" }, { id: 4, kind: "skill", data: {}, status: "unverified", provenance: "cv_quote" }] as FactCard[];
  const change = (fact_ids: number[]): CvChange => ({ slot_id: "s", kind: "bullet", before: "a", after: "b", fact_ids });
  it("blocks when the guard report has a block for the slot", () => {
    expect(guardStateOf(change([3]), [{ code: "x", severity: "block", message: "no", slot_id: "s" }], facts).kind).toBe("blocked");
  });
  it("is a new claim without facts, needs-fact for unconfirmed facts, supported when confirmed", () => {
    expect(guardStateOf(change([]), [], facts).kind).toBe("new-claim");
    expect(guardStateOf(change([4]), [], facts).kind).toBe("needs-fact");
    expect(guardStateOf(change([3]), [], facts).kind).toBe("supported");
  });
  it("needs no fact for a bullet that is left out", () => {
    expect(guardStateOf({ ...change([]), after: null }, [], facts).kind).toBe("removed");
  });
});

describe("why the base CV was used", () => {
  const check = (code: string, severity: GuardCheck["severity"] = "block", slot_id: string | null = null): GuardCheck => ({ code, severity, message: "m", slot_id });
  it.each([
    [[check("slots_unsupported", "info")], /no bullets the app can edit/],
    [[check("invented_metric", "block", "a"), check("invented_skill", "block", "a"), check("verb_drift", "block", "b"), check("too_many_fallbacks")], /blocked 2 of the AI's edits/],
    [[check("llm_failed")], /AI did not give a usable answer/],
    [[check("bad_output")], /AI did not give a usable answer/],
    [[check("no_changes", "info")], /AI proposed no changes/],
    [[check("no_confirmed_facts", "info")], /no confirmed facts/],
    [[check("base_compile_failed"), check("generated_cv_used", "warn")], /LaTeX file did not compile/],
    [[check("not_tailored", "info")], /without the AI/],
    [[check("too_many_pages")], /did not pass the final checks/],
  ])("names the cause", (checks, text) => {
    expect(baseCvReason(checks as GuardCheck[])).toMatch(text as RegExp);
  });
});

describe("CV editor", () => {
  it("cannot accept a blocked suggestion", async () => {
    renderApp("/cv?job=J-0042");
    await screen.findByRole("heading", { name: /AI suggestions/ });
    await waitFor(() => expect(hunk("exp1-b1")).toBeTruthy());
    expect(within(hunk("exp1-b1")).getByText(/Blocked: The number 2M/)).toBeInTheDocument();
    expect(within(hunk("exp1-b1")).getByRole("button", { name: /Accept/ })).toBeDisabled();
    expect(within(hunk("exp1-b1")).getByRole("button", { name: /Dismiss/ })).toBeEnabled();
  });

  it("enables Accept for a new claim only after the user confirms it", async () => {
    renderApp("/cv?job=J-0043");
    await screen.findByRole("heading", { name: /AI suggestions/ });
    await waitFor(() => expect(hunk("exp1-b1")).toBeTruthy());
    const accept = within(hunk("exp1-b1")).getByRole("button", { name: /Accept/ });
    expect(accept).toBeDisabled();
    await userEvent.click(within(hunk("exp1-b1")).getByRole("checkbox"));
    expect(accept).toBeEnabled();
    await userEvent.click(accept);
    expect(await within(hunk("exp1-b1")).findByText("Accepted")).toBeInTheDocument();
    expect(JSON.parse(window.localStorage.getItem("jhp.cv-decisions") ?? "{}")["J-0043"]).toEqual({ "exp1-b1": "accepted" });
  });

  it("needs the backing fact confirmed before Accept works", async () => {
    renderApp("/cv?job=J-0043");
    await waitFor(() => expect(hunk("exp2-b1")).toBeTruthy());
    const accept = within(hunk("exp2-b1")).getByRole("button", { name: /Accept/ });
    expect(accept).toBeDisabled();
    await userEvent.click(within(hunk("exp2-b1")).getByRole("button", { name: /Confirm fact/ }));
    await waitFor(() => expect(getMockState().facts.find((f) => f.id === 4)?.status).toBe("confirmed"));
    await waitFor(() => expect(within(hunk("exp2-b1")).getByRole("button", { name: /Accept/ })).toBeEnabled());
  });

  it("offers the PDF first, then the LaTeX source", async () => {
    renderApp("/cv?job=J-0043");
    const links = await screen.findAllByRole("link", { name: /Download (CV \(PDF\)|LaTeX source)/ });
    expect(links.map((l) => l.getAttribute("aria-label"))).toEqual(["Download CV (PDF)", "Download LaTeX source"]);
  });

  it("says so when a job has no PDF", async () => {
    getMockState().documents = getMockState().documents.filter((d) => d.kind !== "tailored_pdf");
    renderApp("/cv?job=J-0043");
    expect(await screen.findByText(/No PDF exists for this job/)).toBeInTheDocument();
  });

  it("confirms all fact cards", async () => {
    renderApp("/cv");
    await userEvent.click(await screen.findByRole("button", { name: /Confirm all \(1\)/ }));
    await waitFor(() => expect(getMockState().facts.every((f) => f.status === "confirmed")).toBe(true));
  });

  it("has no accessibility violations", async () => {
    const { container } = renderApp("/cv?job=J-0042");
    await waitFor(() => expect(hunk("exp1-b1")).toBeTruthy());
    await screen.findByText(/Facts from your CV/);
    await expectNoA11yViolations(container);
  });
});
