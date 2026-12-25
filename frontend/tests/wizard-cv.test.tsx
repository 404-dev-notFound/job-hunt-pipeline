import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { FactCard } from "@/api/generated/types";
import { getMockState } from "@/mocks/state";
import { expectNoA11yViolations, renderApp } from "./helpers";
import { almostDone } from "./wizard-helpers";

const NOTICE = /cannot build an editable CV/;
const contact = (data: Record<string, unknown>, status: FactCard["status"] = "confirmed", id = 20): FactCard => ({ id, kind: "contact", data, status, provenance: "cv_quote", source_quote: "x", confirmed_at: null });

/** A PDF upload whose facts are all checked, plus the given contact facts. */
function checkedPdf(...extra: FactCard[]) {
  almostDone();
  const state = getMockState();
  state.facts = [...state.facts.map((f) => ({ ...f, status: "confirmed" as const })), ...extra];
  return state;
}

describe("a PDF or Word CV without an editable template", () => {
  it("says so when no confirmed contact fact has a name, and explains what to do", async () => {
    checkedPdf(contact({ email: "person@example.com" }));
    const { container } = renderApp("/setup/3");
    const notice = await screen.findByRole("region", { name: "No editable CV template yet" });
    expect(notice).toHaveTextContent(NOTICE);
    expect(notice).toHaveTextContent(/name/);
    expect(screen.getByLabelText("Your name")).toBeInTheDocument();
    await expectNoA11yViolations(container);
  });

  it("adds the name to the contact fact, confirms it and the template is built", async () => {
    const state = checkedPdf(contact({ email: "person@example.com" }));
    renderApp("/setup/3");
    await userEvent.type(await screen.findByLabelText("Your name"), "Alex Example");
    await userEvent.click(screen.getByRole("button", { name: "Add my name" }));
    await waitFor(() => expect(screen.queryByRole("region", { name: "No editable CV template yet" })).not.toBeInTheDocument());
    expect(state.facts.find((f) => f.id === 20)).toMatchObject({ status: "confirmed", data: { email: "person@example.com", name: "Alex Example" } });
    expect(state.baseCv).toMatchObject({ kind: "base_cv_tex", bootstrap: true });
  });

  it("only sends the name, builds the template from the PATCH alone and never calls confirm-all", async () => {
    const state = checkedPdf(contact({ email: "person@example.com", phone: "123" }));
    renderApp("/setup/3");
    await userEvent.type(await screen.findByLabelText("Your name"), "Alex Example");
    await userEvent.click(screen.getByRole("button", { name: "Add my name" }));
    await waitFor(() => expect(state.baseCv).toMatchObject({ kind: "base_cv_tex" }));
    expect(state.requests.filter((r) => r.path === "/api/facts/confirm-all")).toEqual([]);
  });

  it("never touches a contact fact the user removed: no form, and the fact stays removed", async () => {
    const state = checkedPdf(contact({ email: "wrong@example.com" }, "rejected"));
    renderApp("/setup/3");
    const notice = await screen.findByRole("region", { name: "No editable CV template yet" });
    expect(screen.queryByLabelText("Your name")).not.toBeInTheDocument();
    expect(notice).toHaveTextContent(/LaTeX/);
    expect(notice).toHaveTextContent(/Check again/);
    expect(state.facts.find((f) => f.id === 20)?.status).toBe("rejected");
    expect(state.requests.some((r) => r.method === "PATCH")).toBe(false);
  });

  it("does not confirm a contact fact that was removed in another tab after this screen loaded", async () => {
    const state = checkedPdf(contact({ email: "person@example.com" }));
    renderApp("/setup/3");
    await userEvent.type(await screen.findByLabelText("Your name"), "Alex Example");
    state.facts = state.facts.map((f) => (f.id === 20 ? { ...f, status: "rejected" as const } : f));
    await userEvent.click(screen.getByRole("button", { name: "Add my name" }));
    await waitFor(() => expect(screen.queryByLabelText("Your name")).not.toBeInTheDocument());
    expect(state.facts.find((f) => f.id === 20)).toMatchObject({ status: "rejected", data: { email: "person@example.com" } });
    expect(state.requests.some((r) => r.method === "PATCH")).toBe(false);
  });

  it("keeps text-direction overrides out of the typed name", async () => {
    checkedPdf(contact({ email: "person@example.com" }));
    renderApp("/setup/3");
    const field = await screen.findByLabelText("Your name");
    await userEvent.click(field);
    await userEvent.paste("Alex \u202EExample");
    expect(field).toHaveValue("Alex Example");
  });

  it("does not offer the form when the CV had no contact fact at all, and points to a LaTeX file", async () => {
    checkedPdf();
    renderApp("/setup/3");
    const notice = await screen.findByRole("region", { name: "No editable CV template yet" });
    expect(notice).toHaveTextContent(/LaTeX/);
    expect(screen.queryByLabelText("Your name")).not.toBeInTheDocument();
  });

  it("stays quiet when a confirmed contact fact has a name, when facts are still unchecked, and for a LaTeX CV", async () => {
    const state = checkedPdf(contact({ name: "Alex Example" }));
    const { unmount } = renderApp("/setup/3");
    await screen.findByText("Every fact is checked.");
    expect(screen.queryByRole("region", { name: "No editable CV template yet" })).not.toBeInTheDocument();
    unmount();

    state.facts = [contact({ email: "person@example.com" }), { ...state.facts[0]!, id: 21, status: "unverified" }];
    const second = renderApp("/setup/3");
    await screen.findByRole("heading", { name: "Check the facts, one by one" });
    expect(screen.queryByRole("region", { name: "No editable CV template yet" })).not.toBeInTheDocument();
    second.unmount();

    state.facts = state.facts.map((f) => ({ ...f, status: "confirmed" as const }));
    state.baseCv = { ...state.baseCv!, kind: "base_cv_tex" };
    renderApp("/setup/3");
    await screen.findByText("Every fact is checked.");
    expect(screen.queryByRole("region", { name: "No editable CV template yet" })).not.toBeInTheDocument();
  });
});
