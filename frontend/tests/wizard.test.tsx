import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it } from "vitest";
import { PRIVACY_VERSION } from "@/features/wizard/privacy";
import { MOCK_ACCESS_TOKEN } from "@/mocks/handlers";
import { server } from "@/mocks/server";
import { getMockState, startFreshInstall } from "@/mocks/state";
import { expectNoA11yViolations, renderApp } from "./helpers";
import { almostDone } from "./wizard-helpers";

const KEY = "sk-ant-synthetic-key-1111-wxyz";
const STEP_TITLES = ["Welcome", "AI provider", "Apollo contacts", "Your CV", "Jobs you want", "Schedule", "Job sources", "Gmail alerts", "Browser extension", "Check and run"];
const heading = (step: number) => screen.findByRole("heading", { level: 2, name: STEP_TITLES[step] });
const click = async (name: string | RegExp) => userEvent.click(await screen.findByRole("button", { name }));
const button = (name: string | RegExp) => screen.getByRole("button", { name });

function expectNoKeyAnywhere(): void {
  expect(document.documentElement.outerHTML).not.toContain(KEY);
  for (const input of document.querySelectorAll("input, textarea")) expect((input as HTMLInputElement).value).not.toContain(KEY);
  expect(JSON.stringify({ ...window.localStorage })).not.toContain(KEY);
  expect(JSON.stringify({ ...window.sessionStorage })).not.toContain(KEY);
  expect(window.location.href).not.toContain(KEY);
  expect(document.cookie).not.toContain(KEY);
}

describe("first run, start to finish", () => {
  it("goes from the login link to a queued run using only the browser", async () => {
    startFreshInstall();
    window.history.replaceState(null, "", `/#access=${MOCK_ACCESS_TOKEN}`);
    const { router } = renderApp("/");

    await heading(0);
    expect(getMockState().sessionOpen).toBe(true);
    expect(window.location.href).not.toContain(MOCK_ACCESS_TOKEN);
    expect(screen.getByText(/never applies to a job for you/)).toBeInTheDocument();
    expect(button("Continue")).toBeDisabled();
    await userEvent.click(screen.getByRole("checkbox", { name: /I have read this/ }));
    await click("Continue");

    await heading(1);
    expect(screen.getByText("A Claude subscription is not an API key.")).toBeInTheDocument();
    expect(button("Test key")).toBeDisabled();
    await userEvent.click(screen.getByLabelText("Anthropic API key"));
    await userEvent.paste(KEY);
    await click("Save key");
    await screen.findByText(/ending in wxyz/);
    await click("Test key");
    expect(await screen.findByTestId("test-result")).toHaveTextContent("Test passed. 3 of 3 sample postings were read correctly. Your limits: $3.00 per day, $25.00 per month, $1.00 per run.");
    await click("Continue");

    await heading(2);
    await click("Skip Apollo");

    await heading(3);
    expect(button("Continue")).toBeDisabled();
    await userEvent.upload(screen.getByLabelText("CV file"), new File(["%PDF-"], "cv.pdf", { type: "application/pdf" }));
    await click("This is correct");
    await screen.findByText(/1 confirmed, 1 left to check/);
    await click("Remove");
    await screen.findByText("Every fact is checked.");
    expect(getMockState().facts.map((f) => f.status)).toEqual(["confirmed", "rejected"]);
    await click("Continue");

    await heading(4);
    await userEvent.click(await screen.findByRole("radio", { name: "AI / ML engineering" }));
    expect(button("Continue")).toBeDisabled();
    await click("Add Dubai");
    await userEvent.type(screen.getByLabelText("Locations"), "Remote");
    // Without a language the backend flags most postings and prepares none of them.
    expect(screen.getByText("Add at least one language you speak.")).toBeInTheDocument();
    await click("Add English");
    await click("Continue");

    await heading(5);
    await click("Once a day");
    await click("Continue");
    await heading(6);
    await waitFor(() => expect(button("Continue")).toBeEnabled());
    await click("Continue");
    await heading(7);
    await click("Skip Gmail");
    await heading(8);
    await click("Skip the extension");

    await heading(9);
    await userEvent.click(await screen.findByRole("switch", { name: "Run by itself at these times" }));
    await click("Finish and run now");
    expect(await screen.findByText("The run is waiting to start.")).toBeInTheDocument();

    const state = getMockState();
    expect(state.runs[0]).toMatchObject({ status: "queued", dry_run: false });
    expect(state.wizard.completed_steps).toEqual([0, 1, 2, 3, 4, 5, 6, 7, 8, 9]);
    expect(state.profile).toMatchObject({ template_id: "ai-ml", target_locations: ["Dubai", "Remote"], languages: ["English"] });
    expect(state.schedule).toMatchObject({ enabled: true, slot_times: ["08:00"] });
    expect(state.requests.every((r) => r.headers["x-app"] === "1")).toBe(true);
    expectNoKeyAnywhere();
    await userEvent.click(screen.getByRole("link", { name: "Go to Today" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/"));
    expect(screen.queryByText(/Setup is not finished/)).not.toBeInTheDocument();
  }, 90_000);
});

describe("the API key", () => {
  beforeEach(() => {
    almostDone();
  });

  it("goes only to the secrets endpoint and is gone from the page after saving", async () => {
    const logged: unknown[] = [];
    const original = { log: console.log, error: console.error, warn: console.warn };
    Object.assign(console, { log: (...a: unknown[]) => logged.push(a), error: (...a: unknown[]) => logged.push(a), warn: (...a: unknown[]) => logged.push(a) });
    const bodies: Array<[string, string]> = [];
    server.use(http.all("/api/*", async ({ request }) => void bodies.push([new URL(request.url).pathname + new URL(request.url).search, await request.clone().text()])));
    try {
      renderApp("/setup/1");
      const field = (await screen.findByLabelText("Anthropic API key")) as HTMLInputElement;
      expect(field.type).toBe("password");
      expect(field.autocomplete).toBe("off");
      await userEvent.click(field);
      await userEvent.paste(KEY);
      await click("Replace key");
      await waitFor(() => expect(getMockState().receivedSecrets["ai:anthropic"]).toBe(KEY));
      await waitFor(() => expect(field.value).toBe(""));
      await click("Test key");
      await screen.findByTestId("test-result");
      expectNoKeyAnywhere();
      expect(bodies.filter(([path, body]) => `${path}${body}`.includes(KEY)).map(([path]) => decodeURIComponent(path))).toEqual(["/api/secrets/ai:anthropic"]);
      expect(JSON.stringify(logged)).not.toContain(KEY);
    } finally {
      Object.assign(console, original);
    }
  });

  it("is cleared and not echoed when saving fails", async () => {
    server.use(http.put("/api/secrets/:name", () => HttpResponse.json({ detail: `bad value ${KEY}` }, { status: 422 })));
    renderApp("/setup/1");
    const field = (await screen.findByLabelText("Anthropic API key")) as HTMLInputElement;
    await userEvent.click(field);
    await userEvent.paste(KEY);
    await click("Replace key");
    expect((await screen.findAllByText(/Some values are not valid/)).length).toBeGreaterThan(0);
    await waitFor(() => expect(field.value).toBe(""));
    expectNoKeyAnywhere();
  });

  it("must pass the test again after it is replaced, and a failed test keeps Continue closed", async () => {
    renderApp("/setup/1");
    await heading(1);
    await waitFor(() => expect(button("Continue")).toBeEnabled());
    await userEvent.click(screen.getByLabelText("Anthropic API key"));
    await userEvent.paste("sk-ant-bad-key-0000-zzzz");
    await click("Replace key");
    await waitFor(() => expect(button("Continue")).toBeDisabled());
    await click("Test key");
    expect(await screen.findByTestId("test-result")).toHaveTextContent("Test failed: The provider rejected the key.");
    expect(document.body.textContent).not.toContain("raw provider text");
    expect(button("Continue")).toBeDisabled();
  });

  it("shows the Claude bridge only under the advanced option, off by default, with its warning", async () => {
    renderApp("/setup/1");
    const summary = await screen.findByText("Advanced: experimental option");
    expect(summary.closest("details")).not.toHaveAttribute("open");
    const bridge = document.querySelector<HTMLInputElement>("#provider-claude_cli")!;
    expect(bridge.checked).toBe(false);
    expect(summary.closest("details")).toHaveTextContent(/Whether Anthropic allows this use is not settled/);
    await userEvent.click(summary);
    await userEvent.click(bridge);
    expect(await screen.findByLabelText("Bridge token")).toHaveAttribute("type", "password");
    expect(button("Continue")).toBeDisabled();
  });
});

describe("moving around", () => {
  it("resumes on the saved step and does not open a locked one", async () => {
    const state = startFreshInstall();
    state.settings = { ...state.settings, privacy_ack_version: PRIVACY_VERSION };
    state.wizard = { step: 1, completed_steps: [0], data: { privacy: { acknowledged: true, version: PRIVACY_VERSION } } };
    renderApp("/setup");
    await heading(1);
    const steps = screen.getByRole("navigation", { name: "Setup steps" });
    expect(within(steps).getByRole("link", { name: /AI provider/ })).toHaveAttribute("aria-current", "step");
    expect(within(steps).queryByRole("link", { name: /Schedule/ })).not.toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "1");
  });

  it("clamps a typed address to the furthest open step", async () => {
    startFreshInstall();
    renderApp("/setup/7");
    await heading(0);
  });

  it("goes back by keyboard and moves focus to the new heading", async () => {
    almostDone();
    renderApp("/setup/5");
    await heading(5);
    button("Back").focus();
    await userEvent.keyboard("{Enter}");
    await waitFor(async () => expect(await heading(4)).toHaveFocus());
  });

  it("keeps later choices made in Settings when a step is saved again", async () => {
    almostDone({ enable: { enable_schedule: true }, apollo: { skipped: false, credits_per_run: 9 } });
    const state = getMockState();
    state.settings = { ...state.settings, apollo: { enabled: false, credits_per_run: 2 }, ai: { ...state.settings.ai, caps: { usd_per_day: 0.5 } } };
    state.schedule = { ...state.schedule, enabled: false, slot_times: ["11:00"], tz: "UTC" };
    renderApp("/setup/7");
    await click("Skip Gmail");
    await heading(8);
    expect(state.settings.apollo?.enabled).toBe(false);
    expect(state.settings.ai?.caps?.usd_per_day).toBe(0.5);
    expect(state.schedule).toMatchObject({ enabled: false, slot_times: ["11:00"] });
  });

  it("shows a friendly message, never the server's own text", async () => {
    almostDone();
    server.use(http.put("/api/wizard", () => HttpResponse.json({ detail: "Traceback: /srv/app/secret.py" }, { status: 500 })));
    renderApp("/setup/7");
    await click("Skip Gmail");
    expect(await screen.findByRole("alert")).toHaveTextContent(/The app had a problem/);
    expect(document.body.textContent).not.toContain("Traceback");
  });

  it("explains a load failure and offers a retry", async () => {
    server.use(http.get("/api/wizard", () => HttpResponse.json({ detail: "boom-detail" }, { status: 404 })));
    renderApp("/setup");
    expect(await screen.findByRole("alert")).toHaveTextContent(/not found/);
    expect(document.body.textContent).not.toContain("boom-detail");
    expect(button("Try again")).toBeInTheDocument();
  });
});

describe("CV facts", () => {
  it("does not confirm unchecked facts when the user continues early", async () => {
    almostDone();
    renderApp("/setup/3");
    await click("This is correct");
    await waitFor(() => expect(button("Continue")).toBeEnabled());
    await click("Continue");
    await heading(4);
    expect(getMockState().facts.map((f) => f.status)).toEqual(["confirmed", "unverified"]);
    expect(getMockState().requests.some((r) => r.path === "/api/facts/confirm-all")).toBe(false);
  });

  it("finishes the CV with confirm-all only when nothing is left to check", async () => {
    almostDone();
    const state = getMockState();
    state.facts = state.facts.map((f) => ({ ...f, status: "confirmed" }));
    renderApp("/setup/3");
    await waitFor(() => expect(button("Continue")).toBeEnabled());
    await click("Continue");
    await heading(4);
    expect(state.requests.some((r) => r.path === "/api/facts/confirm-all")).toBe(true);
  });

  it("edits a fact and asks for confirmation again; unsafe text cannot be confirmed", async () => {
    almostDone();
    const state = getMockState();
    state.facts = [{ ...state.facts[0]!, provenance: "user_cannot_confirm", source_quote: null, data: { name: "<b>PyTorch</b>", tools: ["a", "b"] } }];
    renderApp("/setup/3");
    expect(await screen.findByText("<b>PyTorch</b>")).toBeInTheDocument();
    expect(button("This is correct")).toBeDisabled();
    await click("Edit");
    const name = await screen.findByLabelText("name");
    await userEvent.clear(name);
    await userEvent.type(name, "PyTorch");
    await click("Save fact");
    await waitFor(() => expect(getMockState().facts[0]!.data).toEqual({ name: "PyTorch", tools: ["a", "b"] }));
    expect(getMockState().facts[0]!.status).toBe("unverified");
  });

  it("refuses the wrong file, explains a failed read and accepts pasted LaTeX", async () => {
    almostDone();
    renderApp("/setup/3");
    await userEvent.upload(await screen.findByLabelText("CV file"), new File(["x"], "cv.txt"), { applyAccept: false });
    expect(await screen.findByRole("alert")).toHaveTextContent(/Use a PDF, Word/);
    server.use(http.get("/api/tasks/:id", () => HttpResponse.json({ id: 1, kind: "parse_cv", status: "failed", error_code: "empty_cv", created_at: "2026-12-09T09:00:00Z" })));
    await userEvent.click(screen.getByRole("tab", { name: "Paste LaTeX" }));
    await userEvent.type(screen.getByLabelText("LaTeX source of your CV"), "item");
    await click("Use this LaTeX");
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(/No text was found/));
  });

  it.each([
    ["timeout", "gemini", /took too long/],
    ["overloaded", "gemini", /overloaded or has an outage/],
    ["bad_output", "gemini", /could not use the answer/],
    ["provider_rejected", "gemini", /bug in the app/],
    ["quota_exhausted", "gemini", /daily limit for this key is used up.*midnight Pacific time \(about \d\d:\d\d your time\)/],
    ["bad_output", "ollama", /Ollama option cannot read CVs/],
    ["invalid_key", "gemini", /rejected your key/],
    ["network", "gemini", /could not reach the AI provider/],
    ["something_new", "gemini", /could not be read/],
  ] as const)("says what went wrong when reading a CV fails with %s on %s", async (code, provider, message) => {
    almostDone();
    getMockState().settings.ai = { ...getMockState().settings.ai!, provider };
    server.use(http.get("/api/tasks/:id", () => HttpResponse.json({ id: 1, kind: "parse_cv", status: "failed", error_code: code, created_at: "2026-12-09T09:00:00Z" })));
    renderApp("/setup/3");
    await userEvent.upload(await screen.findByLabelText("CV file"), new File(["x"], "cv.pdf"));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(message);
    if (provider !== "ollama") expect(alert).not.toHaveTextContent(/Ollama/);
  });
});

describe("AI key test", () => {
  it.each([
    ["ok", /One full evaluation also worked\./],
    ["failed", /scoring jobs did not work with this provider/],
    ["busy", /too busy to try a full evaluation/],
    ["skipped", /spend limit/],
  ])("says how the sample evaluation went: %s", async (evaluate, message) => {
    almostDone();
    server.use(http.get("/api/tasks/:id", () => HttpResponse.json({ id: 1, kind: "test_ai_key", status: "succeeded", created_at: "2026-12-09T09:00:00Z", result: { ok: true, status: "ok", models: [], detail: null, gate: { passed: 3, total: 3, triage_model: "m", evaluate }, daily: { jobs: 64, better_cvs: 14 } } })));
    renderApp("/setup/1");
    await screen.findByText("Which AI should the app use?");
    await click("Test key");
    expect(await screen.findByTestId("test-result")).toHaveTextContent(message);
    expect(screen.getByTestId("test-result")).toHaveTextContent("about 64 prepared jobs a day; the larger model can write about 14 of the CVs");
  });

  it("tells Gemini users what Google may do with a free key, and nobody else", async () => {
    almostDone();
    renderApp("/setup/1");
    await screen.findByText("Which AI should the app use?");
    await userEvent.click(screen.getByLabelText("Anthropic (recommended)"));
    expect(screen.queryByTestId("gemini-privacy")).not.toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Google Gemini"));
    const notice = screen.getByTestId("gemini-privacy");
    expect(notice).toHaveTextContent("Google may use what the app sends (your CV and job texts) to improve its products");
    expect(notice).toHaveTextContent("prefer a billing-enabled key");
    expect(notice).toHaveTextContent("docs/gemini.md");
    expect(within(notice).queryByRole("link")).not.toBeInTheDocument(); // the app links to no other site (scripts/check_bundle_urls.py)
  });
});

describe("jobs, sources and options", () => {
  it("asks the AI for the Other job type and saves only what the user accepts", async () => {
    almostDone();
    renderApp("/setup/4");
    await userEvent.click(await screen.findByRole("radio", { name: "Other" }));
    expect(button("Continue")).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Describe the jobs you want"), "Teach physics");
    await click("Suggest titles and keywords");
    expect(await screen.findByText("Physics Teacher")).toBeInTheDocument();
    expect(getMockState().profile.target_titles).toEqual(["Machine Learning Engineer"]);
    await click("Continue");
    await heading(5);
    expect(getMockState().profile).toMatchObject({ template_id: "other", target_titles: ["Physics Teacher"], rubric_weights: { skills_match: 1 } });
  });

  it("lets the user ask again with the same words after the AI failed", async () => {
    almostDone();
    server.use(http.get("/api/tasks/:id", ({ params }) => {
      const state = getMockState();
      state.tasks = state.tasks.map((t) => (t.id === Number(params.id) ? { ...t, status: "failed", error_code: "timeout" } : t));
      return HttpResponse.json(state.tasks.find((t) => t.id === Number(params.id)));
    }, { once: true }));
    renderApp("/setup/4");
    await userEvent.click(await screen.findByRole("radio", { name: "Other" }));
    await userEvent.type(screen.getByLabelText("Describe the jobs you want"), "Teach physics");
    await click("Suggest titles and keywords");
    expect(await screen.findByRole("alert")).toHaveTextContent("The AI could not suggest anything. Try again, or change the description.");
    await click("Suggest titles and keywords");
    expect(await screen.findByText("Physics Teacher")).toBeInTheDocument();
    expect(getMockState().tasks.filter((t) => t.kind === "propose_template")).toHaveLength(2);
  });

  it("switches regions, single employers and Y Combinator", async () => {
    almostDone();
    renderApp("/setup/6");
    const region = await screen.findByRole("switch", { name: "United Arab Emirates" });
    expect(region).toBeChecked();
    await userEvent.click(region);
    await waitFor(() => expect(getMockState().sources.every((s) => !s.enabled)).toBe(true));
    await userEvent.click(screen.getByRole("switch", { name: "Y Combinator, remote jobs" }));
    await waitFor(() => expect(getMockState().sources.at(-1)).toMatchObject({ provider: "yc-jobs", enabled: true }));
    await userEvent.click(screen.getByText("Choose single employers"));
    await userEvent.type(screen.getByLabelText("Find an employer"), "Globex");
    await waitFor(() => expect(screen.getByRole("switch", { name: "Globex Example" })).toBeEnabled());
    await userEvent.click(screen.getByRole("switch", { name: "Globex Example" }));
    await waitFor(() => expect(getMockState().sources.find((s) => s.id === 8)?.enabled).toBe(true));
  });

  it("checks a new careers page and shows scraped titles as plain text before adding it", async () => {
    almostDone();
    renderApp("/setup/6");
    const field = await screen.findByLabelText("Careers page address");
    await userEvent.type(field, "http://example.com");
    await click("Check this page");
    expect(await screen.findByRole("alert")).toHaveTextContent("must start with https");
    await userEvent.clear(field);
    await userEvent.type(field, "https://example.com/careers");
    await click("Check this page");
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("not supported yet"));
    await userEvent.clear(field);
    await userEvent.type(field, "https://jobs.lever.co/example");
    await click("Check this page");
    expect(await screen.findByText("<img src=x onerror=alert(1)> Engineer")).toBeInTheDocument();
    expect(document.querySelector("img")).toBeNull();
    expect(getMockState().sources.some((s) => s.scope === "custom")).toBe(false);
    await click("Add this employer");
    expect(await screen.findByRole("switch", { name: "Example Robotics" })).toBeChecked();
  });

  it("turns the extension on only with the warning accepted", async () => {
    almostDone();
    renderApp("/setup/8");
    await userEvent.click(await screen.findByRole("switch", { name: "Accept postings from the extension" }));
    expect(button("Save and continue")).toBeDisabled();
    await userEvent.click(screen.getByRole("checkbox", { name: /accept the risk/ }));
    await click("Save and continue");
    await heading(9);
    expect(getMockState().settings.sources_tiers).toMatchObject({ t2: true, t3: false, t4: false });
  });

  it("offers Gmail sign-in only when the values and a sender are saved", async () => {
    almostDone();
    renderApp("/setup/7");
    await userEvent.click(await screen.findByText("Set up Gmail"));
    for (const label of ["Google OAuth client ID", "Google OAuth client secret"]) {
      await userEvent.type(screen.getByLabelText(label), "synthetic-value");
      await userEvent.click(within(screen.getByLabelText(label).closest("form")!).getByRole("button", { name: "Save key" }));
      await waitFor(() => expect(screen.getByLabelText(label)).toHaveValue(""));
    }
    expect(screen.queryByRole("link", { name: "Connect Gmail" })).not.toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Alert senders"), "alerts@example.com{Enter}");
    await click("Save senders");
    expect(await screen.findByRole("link", { name: "Connect Gmail" })).toHaveAttribute("href", "/api/oauth/gmail/start");
  });

  it("saves Apollo with its limits after the key test", async () => {
    almostDone();
    renderApp("/setup/2");
    await userEvent.type(await screen.findByLabelText("Apollo API key"), "synthetic-apollo-key");
    await click("Save key");
    await waitFor(() => expect(button("Test key")).toBeEnabled());
    await click("Test key");
    expect((await screen.findAllByText("The Apollo key works.")).length).toBeGreaterThan(0);
    await click("Save and continue");
    await heading(3);
    expect(getMockState().settings.apollo).toMatchObject({ enabled: true, credits_per_run: 4 });
  });

  it("says so when a finished run chose no job", async () => {
    almostDone();
    const state = getMockState();
    state.facts = state.facts.map((f) => ({ ...f, status: "confirmed" }));
    server.use(http.get("/api/runs/:id", () => HttpResponse.json({ id: 20, status: "succeeded", trigger: "manual", counts: { qualified: 0 } })));
    renderApp("/setup/9");
    await waitFor(() => expect(button("Finish and run now")).toBeEnabled());
    await click("Finish and run now");
    expect(await screen.findByText(/No job was a clear enough match/)).toBeInTheDocument();
  });

  it("lists what is missing and keeps the run closed", async () => {
    almostDone();
    renderApp("/setup/9");
    expect(await screen.findByRole("link", { name: "Confirm at least one fact from your CV first." })).toHaveAttribute("href", "/setup/3");
    expect(button("Finish and run now")).toBeDisabled();
    await click("Finish without a run");
    expect(await screen.findByText(/Setup is saved/)).toBeInTheDocument();
    expect(getMockState().schedule.enabled).toBe(false);
    expect(getMockState().runs).toEqual([]);
  });
});

describe("accessibility", () => {
  it.each(STEP_TITLES.map((title, step) => [step, title] as const))("step %i, %s, has no violations", async (step) => {
    almostDone();
    const { container } = renderApp(`/setup/${step}`);
    await heading(step);
    await waitFor(() => expect(container.querySelector(".animate-pulse")).toBeNull());
    for (const details of container.querySelectorAll("details")) details.open = true;
    await expectNoA11yViolations(container);
  }, 30_000);
});
