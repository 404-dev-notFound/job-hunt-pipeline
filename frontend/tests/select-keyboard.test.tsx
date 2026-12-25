import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { renderApp } from "./helpers";

// The Animation list has three options: "Follow my system setting", "Reduce motion", "Allow all motion".
async function openList(): Promise<HTMLElement> {
  renderApp("/settings");
  await userEvent.click(await screen.findByRole("tab", { name: "Appearance" }));
  const trigger = screen.getByRole("combobox", { name: "Animation" });
  trigger.focus();
  await userEvent.keyboard("{Enter}");
  await screen.findByRole("listbox");
  await screen.findByRole("option", { name: "Reduce motion" });
  return trigger;
}
const picked = (trigger: HTMLElement, text: string) => waitFor(() => expect(trigger).toHaveTextContent(text));

describe("an open Select list works from the keyboard", () => {
  it("ArrowDown then Enter picks the next option", async () => {
    const trigger = await openList();
    await userEvent.keyboard("{ArrowDown}");
    await userEvent.keyboard("{Enter}");
    await picked(trigger, "Reduce motion");
  });

  it("End then Enter picks the last option, Home the first", async () => {
    const trigger = await openList();
    await userEvent.keyboard("{End}");
    await userEvent.keyboard("{Enter}");
    await picked(trigger, "Allow all motion");
    await userEvent.keyboard("{Enter}");
    await screen.findByRole("listbox");
    await userEvent.keyboard("{Home}");
    await userEvent.keyboard("{Enter}");
    await picked(trigger, "Follow my system setting");
  });

  it("typing the start of an option picks it", async () => {
    const trigger = await openList();
    await userEvent.keyboard("red");
    await userEvent.keyboard("{Enter}");
    await picked(trigger, "Reduce motion");
  });

  it("ArrowUp moves back and Escape closes without changing the choice", async () => {
    const trigger = await openList();
    await userEvent.keyboard("{End}{ArrowUp}{Escape}");
    await waitFor(() => expect(screen.queryByRole("listbox")).not.toBeInTheDocument());
    expect(trigger).toHaveTextContent("Follow my system setting");
  });
});
