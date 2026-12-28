import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { clearUnauthorized } from "@/api/access";
import { server } from "@/mocks/server";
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
    await click("Save without a run");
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
    await click("Save without a run");
    await screen.findByText(/Setup is saved/);
    expect(state.schedule).toMatchObject({ enabled: false, slot_times: ["11:00"] });
  });

  it("reads the schedule at the moment of finishing, not when the screen opened", async () => {
    const state = finishedOnce(false);
    renderApp("/setup/9");
    await screen.findByRole("switch", { name: "Run by itself at these times" });
    // Another tab turns the schedule on and changes its times after this screen loaded.
    state.schedule = { ...state.schedule, enabled: true, slot_times: ["07:30"] };
    await click("Save without a run");
    await screen.findByText(/Setup is saved/);
    expect(state.schedule).toMatchObject({ enabled: true, slot_times: ["07:30"] });
  });

  it("still turns the schedule on when the user switches it on here", async () => {
    const state = finishedOnce(false);
    renderApp("/setup/9");
    await userEvent.click(await screen.findByRole("switch", { name: "Run by itself at these times" }));
    await click("Save without a run");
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

describe("limits and source choices changed elsewhere are not undone", () => {
  it("skips Apollo while keeping the tested OpenAI-compatible connection", async () => {
    almostDone();
    const state = getMockState();
    const ai = {
      ...state.settings.ai,
      provider: "openai_compatible",
      compatible_base_url: "https://inference.example.test/v1",
      compatible_model: "example/chat-model",
    } as const;
    state.settings = { ...state.settings, ai };
    state.wizard = { ...state.wizard, step: 2, completed_steps: [0, 1] };

    renderApp("/setup/2");
    await click("Skip Apollo");

    await screen.findByRole("heading", { level: 2, name: "Your CV" });
    expect(state.settings.ai).toMatchObject({ ...ai, status: "ok" });
    expect(state.wizard.data?.apollo).toMatchObject({ skipped: true });
  });

  it("keeps a spend limit changed in another tab when the last step finishes, and sends only what was edited here", async () => {
    const state = finishedOnce(false);
    renderApp("/setup/9");
    const perMonth = await screen.findByLabelText("Per month (USD)");
    // Another tab lowers the daily limit after this screen loaded.
    state.settings = { ...state.settings, ai: { ...state.settings.ai, caps: { ...state.settings.ai?.caps, usd_per_day: 0.25 } } };
    await userEvent.clear(perMonth);
    await userEvent.type(perMonth, "7");
    await click("Save without a run");
    await screen.findByText(/Setup is saved/);
    expect(state.settings.ai?.caps).toMatchObject({ usd_per_day: 0.25, usd_per_month: 7 });
  });

  it("keeps a spend limit changed in another tab when the AI step is tested", async () => {
    const state = finishedOnce(false);
    renderApp("/setup/1");
    const perDay = await screen.findByLabelText("Per day (USD)");
    state.settings = { ...state.settings, ai: { ...state.settings.ai, caps: { ...state.settings.ai?.caps, usd_per_month: 4 } } };
    await userEvent.clear(perDay);
    await userEvent.type(perDay, "2");
    await click("Test key");
    await screen.findByTestId("test-result");
    expect(state.settings.ai?.caps).toMatchObject({ usd_per_day: 2, usd_per_month: 4 });
  });

  it("keeps a source tier switched on in another tab when the sources step is saved", async () => {
    const state = finishedOnce(false);
    renderApp("/setup/6");
    await waitFor(() => expect(screen.getByRole("button", { name: "Done" })).toBeEnabled());
    state.settings = { ...state.settings, sources_tiers: { t2: false, t3: true, t4: false } };
    await click("Done");
    await screen.findByRole("heading", { level: 2, name: "Change your setup" });
    expect(state.settings.sources_tiers).toMatchObject({ t2: false, t3: true });
  });

  it("keeps a source tier switched on in another tab when the extension step is saved", async () => {
    const state = finishedOnce(false);
    renderApp("/setup/8");
    await userEvent.click(await screen.findByRole("switch", { name: "Accept postings from the extension" }));
    await userEvent.click(screen.getByRole("checkbox", { name: /accept the risk/ }));
    state.settings = { ...state.settings, sources_tiers: { t2: false, t3: false, t4: true } };
    await click("Save changes");
    await screen.findByRole("heading", { level: 2, name: "Change your setup" });
    expect(state.settings.sources_tiers).toMatchObject({ t2: true, t4: true });
  });
});

describe("a limit set back to its first value is saved again", () => {
  const original = (state: ReturnType<typeof finishedOnce>) => state.settings.ai!.caps!.usd_per_day!;

  it("last step: 3 -> 10 saved, then back to 3 and saved", async () => {
    const state = finishedOnce(false);
    const first = original(state);
    renderApp("/setup/9");
    const perDay = await screen.findByLabelText("Per day (USD)");
    await userEvent.clear(perDay);
    await userEvent.type(perDay, "10");
    await click("Save without a run");
    await screen.findByText(/Setup is saved/);
    expect(state.settings.ai?.caps?.usd_per_day).toBe(10);
    await userEvent.clear(perDay);
    await userEvent.type(perDay, String(first));
    await click("Save without a run");
    await waitFor(() => expect(state.settings.ai?.caps?.usd_per_day).toBe(first));
  });

  it("AI step: 10 saved by the test, back to the first value, saved", async () => {
    const state = finishedOnce(false);
    const first = original(state);
    renderApp("/setup/1");
    const perDay = await screen.findByLabelText("Per day (USD)");
    await userEvent.clear(perDay);
    await userEvent.type(perDay, "10");
    await click("Test key");
    await screen.findByTestId("test-result");
    expect(state.settings.ai?.caps?.usd_per_day).toBe(10);
    await userEvent.clear(perDay);
    await userEvent.type(perDay, String(first));
    await click("Save changes");
    await screen.findByRole("heading", { level: 2, name: "Change your setup" });
    expect(state.settings.ai?.caps?.usd_per_day).toBe(first);
  });
});

describe("the strongest-model switch is sent only when it was changed here", () => {
  const opusOf = (state: ReturnType<typeof finishedOnce>) => state.settings.ai?.quality_opus;

  it("an untouched switch keeps what another tab set", async () => {
    const state = finishedOnce(false);
    renderApp("/setup/1");
    await screen.findByLabelText("Per day (USD)");
    state.settings = { ...state.settings, ai: { ...state.settings.ai, quality_opus: true } };
    await click("Test key");
    await screen.findByTestId("test-result");
    expect(opusOf(state)).toBe(true);
  });

  it("a switch the user changed is sent, and later saves follow the live value again", async () => {
    const state = finishedOnce(false);
    renderApp("/setup/1");
    await userEvent.click(await screen.findByRole("switch", { name: /strongest model/ }));
    await click("Test key");
    await screen.findByTestId("test-result");
    expect(opusOf(state)).toBe(true);
    // Another tab turns it off again; this tab did nothing since the save.
    state.settings = { ...state.settings, ai: { ...state.settings.ai, quality_opus: false } };
    await click("Test key");
    await waitFor(() => expect(screen.getByTestId("test-result")).toBeInTheDocument());
    expect(opusOf(state)).toBe(false);
  });
});

describe("automatic runs fail safe", () => {
  const sent = (state: ReturnType<typeof finishedOnce>) => state.requests.filter((r) => r.method === "PUT" && r.path === "/api/wizard").length;

  it("a first Finish that was not switched on leaves the schedule off", async () => {
    almostDone();
    const state = getMockState();
    state.facts = state.facts.map((f) => ({ ...f, status: "confirmed" }));
    renderApp("/setup/9");
    const auto = await screen.findByRole("switch", { name: "Run by itself at these times" });
    await waitFor(() => expect(auto).toBeEnabled());
    expect(auto).not.toBeChecked();
    await click("Finish without a run");
    await screen.findByText(/Setup is saved/);
    expect(state.schedule.enabled).toBe(false);
  });

  it.each([
    ["a server error", () => HttpResponse.json({}, { status: 500 })],
    ["an expired session", () => HttpResponse.json({}, { status: 401 })],
    ["no network", () => HttpResponse.error()],
  ] as const)("a schedule that cannot be read (%s) is shown as off and nothing is saved", async (_label, answer) => {
    const state = finishedOnce(true);
    state.schedule = { ...state.schedule, enabled: false };
    server.use(http.get("/api/schedule", answer as never));
    renderApp("/setup/9");
    // A server error is retried twice (about 3 s) before the screen gives up on the schedule; an expired session shows the login screen.
    await new Promise((resolve) => setTimeout(resolve, 3800));
    const auto = screen.queryByRole("switch", { name: "Run by itself at these times" });
    if (auto) {
      expect(auto).not.toBeChecked();
      const finish = screen.queryByRole("button", { name: "Save without a run" });
      if (finish) await userEvent.click(finish);
      await new Promise((resolve) => setTimeout(resolve, 300));
    }
    expect(sent(state)).toBe(0);
    expect(state.schedule.enabled).toBe(false);
    clearUnauthorized();
  });
});
