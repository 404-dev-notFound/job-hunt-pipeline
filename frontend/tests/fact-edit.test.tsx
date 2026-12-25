import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { MAX_FACT_CHARS, factTextProblem, hasDirectionControls, stripDirectionControls } from "@/features/cv/fact-values";
import { getMockState } from "@/mocks/state";
import { renderApp } from "./helpers";

const RLO = "\u202E";
const ISOLATE = "\u2066";

describe("fact text rules", () => {
  it("counts characters like the API does (code points, not UTF-16 units) and names the limit", () => {
    expect(MAX_FACT_CHARS).toBe(1000);
    expect(factTextProblem("a".repeat(1000), "text")).toBeNull();
    expect(factTextProblem("😀".repeat(1000), "text")).toBeNull();
    expect(factTextProblem("a".repeat(1001), "text")).toMatch(/1 character over the 1,000-character limit/);
    expect(factTextProblem("a".repeat(1250), "text")).toMatch(/250 characters over the 1,000-character limit/);
  });

  it("limits each item of a list to 60 characters", () => {
    expect(factTextProblem(`ok, ${"b".repeat(61)}`, ["x"])).toMatch(/60 characters/);
    expect(factTextProblem("ok, fine", ["x"])).toBeNull();
  });

  it("removes every Unicode direction override and isolate", () => {
    const hidden = "\u202A\u202B\u202C\u202D\u202E\u2066\u2067\u2068\u2069";
    expect(stripDirectionControls(`a${hidden}b`)).toBe("ab");
    expect(stripDirectionControls("plain text, with עברית")).toBe("plain text, with עברית");
  });

  it("keeps the harmless marks that real Hebrew and Arabic text needs (LRM, RLM, ALM) and joiners", () => {
    const marks = "a\u200Eb\u200Fc\u061Cd\u200Ce\u200Df";
    expect(stripDirectionControls(marks)).toBe(marks);
    expect(hasDirectionControls(marks)).toBe(false);
  });
});

describe("editing a fact", () => {
  async function openEdit() {
    renderApp("/cv");
    await userEvent.click((await screen.findAllByRole("button", { name: /^Edit PyTorch/ }))[0]!);
    return screen.findByLabelText("name");
  }

  it("shows a character counter and, over the limit, names the 1,000-character limit and blocks saving", async () => {
    const field = await openEdit();
    expect(screen.getByText("7 of 1,000 characters")).toBeInTheDocument();
    await userEvent.clear(field);
    await userEvent.click(field);
    await userEvent.paste("x".repeat(1003));
    expect(await screen.findByText("1,003 of 1,000 characters")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("3 characters over the 1,000-character limit");
    expect(field).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("button", { name: "Save fact" })).toBeDisabled();
    expect(getMockState().requests.some((r) => r.method === "PATCH")).toBe(false);
  });

  it("removes pasted direction overrides, says so, and never sends them", async () => {
    const field = await openEdit();
    await userEvent.clear(field);
    await userEvent.click(field);
    await userEvent.paste(`Py${RLO}Torch${ISOLATE}`);
    expect(field).toHaveValue("PyTorch");
    expect(screen.getByText(/text-direction characters were removed/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Save fact" }));
    await waitFor(() => expect(getMockState().facts.find((f) => f.id === 3)?.data.name).toBe("PyTorch"));
    expect(JSON.stringify(getMockState().facts)).not.toMatch(/[\u202A-\u202E\u2066-\u2069]/);
  });
});
