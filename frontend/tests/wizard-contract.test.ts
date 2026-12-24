import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { ApiError, TaskTimeoutError } from "@/api/client";
import type { Settings, Source } from "@/api/generated/types";
import { textToValue, valueToText } from "@/features/cv/fact-values";
import { wizardError } from "@/features/wizard/api";
import { DEFAULT_CAPS, capDraft, parseCaps } from "@/features/wizard/CapsFields";
import { PRIVACY_POINTS, PRIVACY_VERSION } from "@/features/wizard/privacy";
import { idsToSwitch, regionGroups, urlProblem } from "@/features/wizard/source-groups";
import { completedSteps, furthestStep, isFirstVisit, savedBlocks, STEPS } from "@/features/wizard/steps";
import { parseSlots } from "@/features/wizard/steps/ScheduleStep";
import { addItems } from "@/features/wizard/TokenList";
import { friendlyError } from "@/lib/friendly-error";
import { WIZARD_KEYS, WIZARD_REQUIRED } from "@/mocks/wizard";

const backend = (path: string) => readFileSync(resolve(__dirname, "../../backend", path), "utf8");

describe("the wizard matches the backend", () => {
  it("has the same steps in the same order, with the same required ones", () => {
    const source = backend("jhp/onboarding/steps.py");
    const keys = [...source.slice(source.indexOf("STEP_KEYS"), source.indexOf("STEP_BY_KEY")).matchAll(/(\d): "(\w+)"/g)].map((m) => [Number(m[1]), m[2]]);
    const required = /REQUIRED_STEPS[^=]*= \(([\d, ]+)\)/.exec(source)![1]!.split(",").map(Number);
    expect(STEPS.map((s) => [s.number, s.key])).toEqual(keys);
    expect(STEPS.filter((s) => !s.optional).map((s) => s.number)).toEqual(required);
    expect(WIZARD_KEYS).toEqual(keys.map(([, key]) => key));
    expect(WIZARD_REQUIRED).toEqual(required);
  });

  it("shows the same privacy notice", () => {
    const source = backend("jhp/onboarding/privacy.py");
    expect(source).toContain(`PRIVACY_VERSION = "${PRIVACY_VERSION}"`);
    const points = [...source.slice(source.indexOf("PRIVACY_POINTS"), source.indexOf("class PrivacyNotice")).matchAll(/^ {4}"(.+)",$/gm)].map((m) => m[1]);
    expect(PRIVACY_POINTS).toEqual(points);
  });

  it("uses the spend limits of the contract", () => {
    const source = backend("contracts/models.py");
    for (const [key, value] of Object.entries(DEFAULT_CAPS)) {
      const found = new RegExp(`${key}: (?:float|int) = Field\\(([\\d._]+)`).exec(source)![1]!;
      expect(Number(found.replaceAll("_", ""))).toBe(value);
    }
  });
});

describe("wizard state", () => {
  const settings = { privacy_ack_version: PRIVACY_VERSION, ai: { status: "ok" } } as Settings;
  const state = { step: 4, completed_steps: [0, 1, 2], data: { privacy: {}, ai: {}, tasks: { x: 1 }, template_id: "ai-ml" } };

  it("counts only steps that the API would still accept", () => {
    expect(completedSteps(state, settings)).toEqual([0, 1]); // step 2 has no saved answers
    expect(completedSteps(state, { ...settings, ai: { status: "invalid_key" } })).toEqual([0]);
    expect(completedSteps(state, { ...settings, privacy_ack_version: "old" })).toEqual([1]);
    expect(Object.keys(savedBlocks(state))).toEqual(["privacy", "ai"]);
  });

  it("limits the furthest screen to the first unfinished required step", () => {
    expect([[], [0], [0, 1], [0, 1, 4], [0, 1, 4, 5]].map(furthestStep)).toEqual([0, 1, 4, 5, 9]);
  });

  it("knows a first visit", () => {
    expect(isFirstVisit(undefined)).toBe(false);
    expect(isFirstVisit({ wizard: { step: 0, completed_steps: [] } })).toBe(true);
    expect(isFirstVisit({ wizard: { step: 1, completed_steps: [0] } })).toBe(false);
  });
});

describe("friendly errors", () => {
  const api = (status: number, detail: unknown) => new ApiError(status, "RAW", { detail });
  it("never passes server text through", () => {
    const raw = "sqlite3.OperationalError: no such table /srv/app";
    for (const error of [api(500, raw), api(409, raw), api(422, raw), api(418, raw), new Error(raw), raw, null]) expect(friendlyError(error)).not.toContain("sqlite3");
    expect(friendlyError(api(422, [{ loc: ["body", "target_titles", 0], msg: raw }]))).toBe("Check these values: job titles.");
    expect(friendlyError(api(409, { reasons: ["no_key_saved", "constructor"] }))).toBe("Save a key first.");
  });
  it("explains the usual problems", () => {
    expect(friendlyError(new TypeError("fetch failed"))).toMatch(/could not be reached/);
    expect(friendlyError(new TaskTimeoutError())).toMatch(/longer than expected/);
    expect(friendlyError(api(422, "the file is empty"))).toBe("That file is empty.");
    expect(wizardError(api(422, [{ loc: ["completed_steps", 1], msg: "x" }]))).toMatch(/Step 2, AI provider/);
    expect(wizardError(api(422, [{ loc: ["step"], msg: "x" }]))).toMatch(/earlier required steps/);
  });
});

describe("wizard inputs", () => {
  it("checks careers page addresses", () => {
    expect(urlProblem("https://jobs.lever.co/example")).toBeNull();
    for (const bad of ["", "example.com/jobs", "http://example.com", "https://user:pw@example.com", "https://localhost/x", "https://192.168.1.1/x", "https://[::1]/x", "https://nas.local/", `https://example.com/${"a".repeat(2100)}`]) expect(urlProblem(bad), bad).toEqual(expect.any(String));
  });

  it("parses run times and limits", () => {
    expect(parseSlots("08:00, 18:30")).toEqual(["08:00", "18:30"]);
    for (const bad of ["", "25:00", "8:00", "08:00, 08:00", Array.from({ length: 9 }, (_, i) => `0${i}:00`).join(",")]) expect(parseSlots(bad)).toBeNull();
    expect(parseCaps({ ...capDraft({}), usd_per_day: "5" }, { tokens_per_run: 9 })).toEqual({ tokens_per_run: 9, usd_per_day: 5, usd_per_month: 25, usd_per_run: 1 });
    for (const bad of ["", "-1", "abc"]) expect(parseCaps({ ...capDraft({}), usd_per_day: bad }, {})).toBeNull();
  });

  it("adds list items without blanks, duplicates or overflow", () => {
    expect(addItems(["Dubai"], " dubai, Abu  Dhabi,\n,Remote", 3)).toEqual(["Dubai", "Abu Dhabi", "Remote"]);
    expect(addItems(["a"], "b,c", 2)).toEqual(["a", "b"]);
  });

  it("keeps the type of a fact value when it is edited", () => {
    expect(valueToText(["a", "b"])).toBe("a, b");
    expect(valueToText(null)).toBe("");
    expect(textToValue("a, c", ["a", "b"])).toEqual(["a", "c"]);
    expect(textToValue("4", 3)).toBe(4);
    expect(textToValue("", null)).toBeNull();
    expect(textToValue("true", true)).toBe(true);
    expect(textToValue("New", "Old")).toBe("New");
  });

  it("groups sources with the UAE first and switches on only what can be read", () => {
    const make = (id: number, over: Partial<Source>): Source => ({ id, name: `S${id}`, kind: "ats_api", scope: "seed", provider: "lever", region: "uae", enabled: false, ...over });
    const groups = regionGroups([make(1, { region: "europe" }), make(2, {}), make(3, { provider: null }), make(4, { scrape_status: "blocked" }), make(5, { enabled: true }), make(6, { scope: "custom" }), make(7, { retired: true })]);
    expect(groups.map((g) => g.region)).toEqual(["uae", "europe"]);
    expect(idsToSwitch(groups[0]!, true)).toEqual([2]);
    expect(idsToSwitch(groups[0]!, false)).toEqual([5]);
  });
});
