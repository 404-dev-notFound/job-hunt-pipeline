import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { renderApp } from "./helpers";

describe("reduced motion", () => {
  it("has a prefers-reduced-motion block and a user override in the stylesheet", () => {
    const css = readFileSync(resolve(__dirname, "../src/styles/index.css"), "utf8");
    expect(css).toMatch(/@media \(prefers-reduced-motion: reduce\)/);
    expect(css).toMatch(/html\[data-motion="reduce"\]/);
    expect(css.replace(/\/\*[^]*?\*\//g, "")).not.toMatch(/transition:\s*all/);
  });

  it("defaults to following the system and lets the user force reduced motion", async () => {
    renderApp("/settings");
    await screen.findByRole("heading", { name: "Settings" });
    expect(document.documentElement.dataset.motion).toBe("full");
    await userEvent.click(screen.getByRole("tab", { name: "Appearance" }));
    await userEvent.click(screen.getByRole("combobox", { name: "Animation" }));
    await userEvent.click(await screen.findByRole("option", { name: "Reduce motion" }));
    await waitFor(() => expect(document.documentElement.dataset.motion).toBe("reduce"));
  });
});
