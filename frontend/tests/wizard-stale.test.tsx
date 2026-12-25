import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { getMockState } from "@/mocks/state";
import { renderApp } from "./helpers";
import { almostDone } from "./wizard-helpers";

const click = async (name: string | RegExp) => userEvent.click(await screen.findByRole("button", { name }));

/** Setup that was finished once (so the schedule is applied) and has everything the last step needs. */
function finishedOnce(enable: boolean) {
  almostDone({ enable: { enable_schedule: enable } });
  const state = getMockState();
  state.wizard = { ...state.wizard, completed_steps: [0, 1, 2, 3, 4, 5, 6, 7, 8, 9] };
  state.facts = state.facts.map((f) => ({ ...f, status: "confirmed" }));
  return state;
}

describe("a schedule changed in Settings is not undone by the wizard", () => {
  it("shows the live schedule on its screen and keeps it when the last step finishes (Settings: on, 09:00)", async () => {
    const state = finishedOnce(false);
    state.schedule = { ...state.schedule, enabled: true, slot_times: ["09:00"], tz: "Asia/Dubai", catch_up_window_h: 6 };
    renderApp("/setup/9");
    const auto = await screen.findByRole("switch", { name: "Run by itself at these times" });
    await waitFor(() => expect(auto).toBeChecked());
    expect(await screen.findByText("09:00 (Asia/Dubai)")).toBeInTheDocument();
    await click("Finish without a run");
    await screen.findByText(/Setup is saved/);
    expect(state.schedule).toMatchObject({ enabled: true, slot_times: ["09:00"], tz: "Asia/Dubai", catch_up_window_h: 6 });
  });

  it("does not turn paid automatic runs back on when Settings switched them off", async () => {
    const state = finishedOnce(true);
    state.schedule = { ...state.schedule, enabled: false, slot_times: ["11:00"], tz: "UTC" };
    renderApp("/setup/9");
    const auto = await screen.findByRole("switch", { name: "Run by itself at these times" });
    await screen.findByText("11:00 (UTC)");
    expect(auto).not.toBeChecked();
    await click("Finish without a run");
    await screen.findByText(/Setup is saved/);
    expect(state.schedule).toMatchObject({ enabled: false, slot_times: ["11:00"] });
  });

  it("reads the schedule at the moment of finishing, not when the screen opened", async () => {
    const state = finishedOnce(false);
    renderApp("/setup/9");
    await screen.findByRole("switch", { name: "Run by itself at these times" });
    // Another tab turns the schedule on and changes its times after this screen loaded.
    state.schedule = { ...state.schedule, enabled: true, slot_times: ["07:30"] };
    await click("Finish without a run");
    await screen.findByText(/Setup is saved/);
    expect(state.schedule).toMatchObject({ enabled: true, slot_times: ["07:30"] });
  });

  it("still turns the schedule on when the user switches it on here", async () => {
    const state = finishedOnce(false);
    renderApp("/setup/9");
    await userEvent.click(await screen.findByRole("switch", { name: "Run by itself at these times" }));
    await click("Finish without a run");
    await screen.findByText(/Setup is saved/);
    expect(state.schedule.enabled).toBe(true);
  });

  it("shows the live times on the Schedule step", async () => {
    const state = finishedOnce(true);
    state.schedule = { ...state.schedule, slot_times: ["09:00", "21:00"], tz: "Asia/Dubai", catch_up_window_h: 3 };
    renderApp("/setup/5");
    expect(await screen.findByLabelText("Run times")).toHaveValue("09:00, 21:00");
    expect(screen.getByLabelText("Time zone")).toHaveValue("Asia/Dubai");
    expect(screen.getByLabelText(/Catch up after sleep/)).toHaveValue(3);
  });

  it("uses the answers saved in the wizard until the schedule has been applied once", async () => {
    almostDone();
    renderApp("/setup/5");
    expect(await screen.findByLabelText("Run times")).toHaveValue("08:00");
  });
});
