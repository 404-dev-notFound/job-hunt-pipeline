import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { getMockState } from "@/mocks/state";
import { expectNoA11yViolations, renderApp } from "./helpers";

const SECRET = "sk-ant-synthetic-key-0000-wxyz";

describe("Settings: AI key", () => {
  it("accepts a key write-only: never shown again, field cleared, only last four returned", async () => {
    const { container } = renderApp("/settings");
    await userEvent.click(await screen.findByRole("tab", { name: "AI" }));
    const field = (await screen.findByLabelText("Anthropic API key")) as HTMLInputElement;
    expect(field.type).toBe("password");
    await userEvent.click(field);
    await userEvent.paste(SECRET);
    await userEvent.click(screen.getByRole("button", { name: /Replace key|Save key/ }));
    await waitFor(() => expect(getMockState().receivedSecrets["ai:anthropic"]).toBe(SECRET));
    await waitFor(() => expect(field.value).toBe(""));
    expect(await screen.findByText(/ending in wxyz/)).toBeInTheDocument();
    expect(container.innerHTML).not.toContain(SECRET);
    expect(document.body.textContent).not.toContain(SECRET);
    expect(window.localStorage.length).toBe(0);
  });

  it("tests the connection through a task and reports the result", async () => {
    renderApp("/settings");
    await userEvent.click(await screen.findByRole("tab", { name: "AI" }));
    await userEvent.click(await screen.findByRole("button", { name: "Test connection" }));
    expect((await screen.findAllByText("The key works.")).length).toBeGreaterThan(0);
  });
});

describe("Settings: schedule, sources, appearance", () => {
  it("saves a schedule preset and validates times", async () => {
    renderApp("/settings");
    await userEvent.click(await screen.findByRole("tab", { name: "Schedule" }));
    await userEvent.click(await screen.findByRole("button", { name: "Twice a day" }));
    await userEvent.click(screen.getByRole("button", { name: "Save schedule" }));
    await waitFor(() => expect(getMockState().schedule.slot_times).toEqual(["08:00", "18:00"]));
    const slots = screen.getByLabelText(/Run times/);
    await userEvent.clear(slots);
    await userEvent.type(slots, "25:99");
    expect(await screen.findByRole("alert")).toHaveTextContent(/Use times like/);
    expect(screen.getByRole("button", { name: "Save schedule" })).toBeDisabled();
  });

  it("shows ToS warnings for the risky tiers and keeps them off", async () => {
    renderApp("/settings");
    await userEvent.click(await screen.findByRole("tab", { name: "Sources" }));
    const t3 = await screen.findByRole("switch", { name: /Guest search tool/ });
    expect(t3).not.toBeChecked();
    expect(screen.getAllByText(/break a site's terms of use/).length).toBe(2);
    await userEvent.click(t3);
    await waitFor(() => expect(getMockState().settings.sources_tiers?.t3).toBe(true));
  });

  it("toggles a source", async () => {
    renderApp("/settings");
    await userEvent.click(await screen.findByRole("tab", { name: "Sources" }));
    await userEvent.click(await screen.findByRole("switch", { name: "Globex Example" }));
    await waitFor(() => expect(getMockState().sources.find((s) => s.id === 8)?.enabled).toBe(true));
  });

  it("changes the animation preference and applies it", async () => {
    renderApp("/settings");
    await userEvent.click(await screen.findByRole("tab", { name: "Appearance" }));
    await userEvent.click(screen.getByRole("combobox", { name: "Animation" }));
    await userEvent.click(await screen.findByRole("option", { name: "Reduce motion" }));
    await waitFor(() => expect(document.documentElement.dataset.motion).toBe("reduce"));
    expect(window.localStorage.getItem("jhp.motion")).toBe("always");
  });
});

describe("Settings: privacy and data", () => {
  it("groups the log by run, by host only, and links to the run", async () => {
    const { container } = renderApp("/settings");
    await userEvent.click(await screen.findByRole("tab", { name: "Privacy and data" }));
    const group = await screen.findByRole("button", { name: /^Run 12/ });
    expect(group).toHaveAttribute("aria-expanded", "false");
    expect(getMockState().requests.some((r) => r.path.includes("/network"))).toBe(false); // loaded only when opened
    await userEvent.click(group);
    const table = await screen.findByRole("table", { name: "Connections of run 12" });
    expect(within(table).getByText("boards.example.com")).toBeInTheDocument();
    expect(screen.getByText("14 connections, 1 host")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open run 12" })).toHaveAttribute("href", "/activity/12");
    await expectNoA11yViolations(container);
    await userEvent.click(group);
    expect(screen.queryByRole("table", { name: "Connections of run 12" })).not.toBeInTheDocument();
  });

  it("keeps the connections made outside of runs", async () => {
    renderApp("/settings");
    await userEvent.click(await screen.findByRole("tab", { name: "Privacy and data" }));
    await userEvent.click(await screen.findByRole("button", { name: /^Outside of runs/ }));
    const table = await screen.findByRole("table", { name: "Outbound connections" });
    expect(within(table).getByText("boards.example.com")).toBeInTheDocument();
  });

  it("requires the exact typed phrase before delete-everything", async () => {
    renderApp("/settings");
    await userEvent.click(await screen.findByRole("tab", { name: "Privacy and data" }));
    await userEvent.click(await screen.findByRole("button", { name: "Delete everything" }));
    const dialog = await screen.findByRole("dialog");
    const confirm = within(dialog).getAllByRole("button", { name: "Delete everything" }).at(-1)!;
    expect(confirm).toBeDisabled();
    const input = within(dialog).getByLabelText(/Type DELETE EVERYTHING/);
    await userEvent.type(input, "delete everything");
    expect(confirm).toBeDisabled();
    await userEvent.clear(input);
    await userEvent.type(input, "DELETE EVERYTHING");
    expect(confirm).toBeEnabled();
    await userEvent.click(confirm);
    await waitFor(() => expect(getMockState().deleted).toBe(true));
  });

  it("exports data and offers the download", async () => {
    renderApp("/settings");
    await userEvent.click(await screen.findByRole("tab", { name: "Privacy and data" }));
    await userEvent.click(await screen.findByRole("button", { name: "Export my data" }));
    expect(await screen.findByRole("link", { name: "Download export" })).toHaveAttribute("href", "/api/documents/99/download");
  });

  it("shows a new ingest token once", async () => {
    renderApp("/settings");
    await userEvent.click(await screen.findByRole("tab", { name: "Connections" }));
    await userEvent.type(await screen.findByLabelText("Label"), "Laptop");
    await userEvent.click(screen.getByRole("button", { name: "Create token" }));
    expect(await screen.findByText(/will not be shown again/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "I have copied it" }));
    expect(screen.queryByText(/will not be shown again/)).toBeNull();
  });
});

describe("Settings accessibility", () => {
  it.each(["Setup", "AI", "Schedule", "Sources", "Connections", "Appearance", "Privacy and data"])("%s tab has no violations", async (tab) => {
    const { container } = renderApp("/settings");
    await userEvent.click(await screen.findByRole("tab", { name: tab }));
    await screen.findByRole("tabpanel");
    await new Promise((r) => setTimeout(r, 300));
    await expectNoA11yViolations(container);
  });
});
