import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { getMockState } from "@/mocks/state";
import { expectNoA11yViolations, renderApp } from "./helpers";
import { almostDone } from "./wizard-helpers";

const click = async (name: string | RegExp) => userEvent.click(await screen.findByRole("button", { name }));
const overview = () => screen.findByRole("heading", { level: 2, name: "Change your setup" });

/** Setup finished, with automatic runs on: the state of somebody who comes back to change something. */
function finished() {
  almostDone({ enable: { enable_schedule: true } });
  const state = getMockState();
  state.wizard = { ...state.wizard, completed_steps: [0, 1, 2, 3, 4, 5, 6, 7, 8, 9] };
  state.schedule = { ...state.schedule, enabled: true, slot_times: ["09:00"], tz: "Asia/Dubai" };
  state.facts = state.facts.map((f) => ({ ...f, status: "confirmed" }));
  return state;
}

describe("changing setup after it is finished", () => {
  it("opens an overview with the values saved now and a link to every part", async () => {
    finished();
    const { container } = renderApp("/setup");
    await overview();
    expect(await screen.findByText("Now: Machine Learning Engineer in Dubai")).toBeInTheDocument();
    expect(await screen.findByText("Now: 09:00 (Asia/Dubai)")).toBeInTheDocument();
    expect(within(screen.getByRole("main")).getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual(Array.from({ length: 10 }, (_, n) => `/setup/${n}`));
    await expectNoA11yViolations(container);
  });

  it("is the first section of Settings too", async () => {
    finished();
    const { router } = renderApp("/settings");
    await overview();
    await userEvent.click(screen.getByRole("link", { name: /Jobs you want/ }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/setup/4"));
  });

  it("shows the saved profile, saves one change and touches nothing else", async () => {
    const state = finished();
    const before = structuredClone({ profile: state.profile, settings: state.settings, schedule: state.schedule, secrets: state.secrets });
    const { router } = renderApp("/setup/4");
    expect(await screen.findByText("Machine Learning Engineer")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Job titles"), "Data Scientist{Enter}");
    await click("Save changes");
    await overview();
    expect(router.state.location.pathname).toBe("/setup");
    expect(state.profile).toMatchObject({ target_titles: ["Machine Learning Engineer", "Data Scientist"], target_locations: before.profile.target_locations, languages: before.profile.languages });
    expect(state.settings.ai).toEqual(before.settings.ai);
    expect(state.schedule).toMatchObject({ enabled: true, slot_times: ["09:00"], tz: "Asia/Dubai" });
    expect(state.secrets).toEqual(before.secrets);
    expect(state.wizard.completed_steps).toHaveLength(10);
  });

  it("changes the provider while automatic runs are on, keeps the old key and closes the step again", async () => {
    const state = finished();
    state.secrets = [...state.secrets, { name: "ai:gemini", last4: "abcd", status: "ok" }];
    renderApp("/setup/1");
    expect(await screen.findByText(/ending in wxyz/)).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Google Gemini"));
    await click("Test key");
    expect(await screen.findByTestId("test-result")).toHaveTextContent("Test passed.");
    await click("Save changes");
    await overview();
    expect(state.settings.ai?.provider).toBe("gemini");
    expect(state.schedule.enabled).toBe(true);
    expect(state.secrets.map((s) => s.name)).toEqual(["ai:anthropic", "ai:gemini"]);
    expect(state.receivedSecrets).toEqual({});
    expect(state.wizard.completed_steps).toContain(1);
  });

  it("lets other parts be changed while the AI key is broken", async () => {
    const state = finished();
    state.settings = { ...state.settings, ai: { ...state.settings.ai, status: "no_credit" } };
    renderApp("/setup/5");
    const times = await screen.findByLabelText("Run times");
    await userEvent.clear(times);
    await userEvent.type(times, "07:00");
    await click("Save changes");
    await overview();
    expect(state.schedule).toMatchObject({ enabled: true, slot_times: ["07:00"] });
  });

  it("goes back without saving", async () => {
    const state = finished();
    renderApp("/setup/5");
    await userEvent.type(await screen.findByLabelText("Run times"), ", 21:00");
    await click("Back to setup");
    await overview();
    expect(state.requests.some((r) => r.method === "PUT")).toBe(false);
  });

  it("offers to switch Apollo off only when it is on, and has no other skip buttons", async () => {
    const state = finished();
    state.settings = { ...state.settings, apollo: { enabled: true, credits_per_run: 4 } };
    renderApp("/setup/2");
    await click("Turn Apollo off");
    await overview();
    expect(state.settings.apollo?.enabled).toBe(false);
    await userEvent.click(screen.getByRole("link", { name: /Apollo contacts/ }));
    await screen.findByLabelText("Apollo API key");
    expect(screen.queryByRole("button", { name: /Skip|Turn Apollo off/ })).not.toBeInTheDocument();
  });
});

describe("before setup is finished", () => {
  it("links only the parts that can be opened", async () => {
    almostDone();
    getMockState().wizard = { ...getMockState().wizard, step: 4, completed_steps: [0, 1, 2, 3] };
    renderApp("/settings");
    expect(await screen.findByRole("heading", { level: 2, name: "Finish your setup" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Jobs you want/ })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Schedule/ })).not.toBeInTheDocument();
  });
});
