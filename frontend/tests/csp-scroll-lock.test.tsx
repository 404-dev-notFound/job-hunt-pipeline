import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { renderApp } from "./helpers";

// The page's CSP has no style-src 'unsafe-inline' (backend/jhp/api/guards.py), so a <style> element added by script is blocked and the
// browser reports an error. The overlay libraries add one to lock page scrolling; the app locks scrolling from its own stylesheet instead.
const injectedStyles = (): number => document.querySelectorAll("style").length;
const LOCK = "data-scroll-locked";

describe("overlays lock page scrolling without injecting a style element", () => {
  it("fact Edit dialog", async () => {
    renderApp("/cv");
    const before = injectedStyles();
    await userEvent.click((await screen.findAllByRole("button", { name: /^Edit / }))[0]!);
    await screen.findByRole("dialog", { name: "Edit fact" });
    expect(document.body).toHaveAttribute(LOCK);
    expect(injectedStyles()).toBe(before);
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(document.body).not.toHaveAttribute(LOCK);
    expect(injectedStyles()).toBe(before);
  });

  it("Move menu", async () => {
    renderApp("/jobs");
    const before = injectedStyles();
    await userEvent.click((await screen.findAllByRole("button", { name: /^Move .* to/ }))[0]!);
    await screen.findAllByRole("menuitem");
    expect(injectedStyles()).toBe(before);
  });

  it("Select list: the only style element is Radix's scrollbar rule for its viewport (kept for keyboard use, mirrored in index.css)", async () => {
    renderApp("/settings");
    await userEvent.click(await screen.findByRole("tab", { name: "Appearance" }));
    const before = injectedStyles();
    await userEvent.click(screen.getByRole("combobox", { name: "Animation" }));
    await screen.findByRole("option", { name: "Reduce motion" });
    expect(document.body).toHaveAttribute(LOCK);
    const added = [...document.querySelectorAll("style")].map((s) => s.textContent ?? "");
    expect(added.length - before).toBeLessThanOrEqual(1);
    for (const css of added) expect(css).toMatch(/^\[data-radix-select-viewport\]\{scrollbar-width:none/);
  });
});
