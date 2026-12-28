import { http, HttpResponse, type HttpHandler } from "msw";
import type * as T from "@/api/generated/types";
import { fixtures } from "./fixtures";
import { getMockState } from "./state";
import { putWizard, wizardHandlers } from "./wizard";

/** Synthetic login token the mock API accepts at POST /api/session. */
export const MOCK_ACCESS_TOKEN = "mock-access-token-0123456789";
const json = (body: unknown, status = 200) => HttpResponse.json(body as never, { status });
const notFound = () => json({ detail: "not found" }, 404);
const nowIso = () => new Date().toISOString();

/** Like _refresh_bootstrap in backend/jhp/api/routers/cv.py: a PDF or Word upload gets an editable template only when a confirmed contact fact has a name. */
function bootstrapBaseCv(state: ReturnType<typeof getMockState>): void {
  const named = state.facts.some((f) => f.kind === "contact" && f.status === "confirmed" && typeof f.data.name === "string" && f.data.name.trim() !== "");
  if (state.baseCv?.kind === "cv_upload" && named) state.baseCv = { ...state.baseCv, kind: "base_cv_tex", file_name: "cv-bootstrap.tex", slots: 6, bootstrap: true };
}

function addTask(kind: T.TaskKind, result: Record<string, unknown> | null = { ok: true }): T.Task {
  const state = getMockState();
  const task: T.Task = {
    id: state.tasks.length + 100,
    kind,
    payload: {},
    status: "succeeded",
    result,
    error_code: null,
    created_at: nowIso(),
    finished_at: nowIso(),
  };
  state.tasks.push(task);
  return task;
}

function filterJobs(url: URL): T.Job[] {
  const { jobs } = getMockState();
  const status = url.searchParams.get("status");
  const min = Number(url.searchParams.get("min_score") ?? "");
  const q = (url.searchParams.get("q") ?? "").toLowerCase();
  return jobs.filter((job) => {
    if (status && job.status !== status) return false;
    if (url.searchParams.get("min_score") && (job.score_5 ?? 0) < min) return false;
    if (q && !`${job.company ?? ""} ${job.role ?? ""} ${job.location ?? ""}`.toLowerCase().includes(q)) return false;
    return true;
  });
}

const USER_STATUSES = ["Applied", "Skipped", "Interview", "Rejected", "Offer"];

export const handlers: HttpHandler[] = [
  // Record every request so tests can assert on headers.
  http.all("/api/*", ({ request }) => {
    const headers: Record<string, string> = {};
    request.headers.forEach((value, key) => {
      headers[key] = value;
    });
    getMockState().requests.push({ method: request.method, path: new URL(request.url).pathname, headers });
  }),
  http.post("/api/session", async ({ request }) => {
    const body = (await request.json()) as { token?: string };
    if (body.token !== MOCK_ACCESS_TOKEN) return json({ detail: "invalid access token" }, 401);
    getMockState().sessionOpen = true;
    return new HttpResponse(null, { status: 204 });
  }),
  http.delete("/api/session", () => {
    getMockState().sessionOpen = false;
    return new HttpResponse(null, { status: 204 });
  }),
  http.get("/healthz", () => json(fixtures.health)),
  http.get("/api/time", () => json(fixtures.time)),
  http.get("/api/version", () => json(fixtures.version)),
  http.get("/api/settings", () => json({ ...getMockState().settings, wizard: getMockState().wizard })),
  http.put("/api/settings", async ({ request }) => {
    const body = (await request.json()) as T.SettingsUpdate;
    const state = getMockState();
    state.settings = { ...state.settings, ...body, ai: { ...state.settings.ai, ...body.ai } } as T.Settings;
    return json(state.settings);
  }),
  http.get("/api/secrets", () => json(getMockState().secrets)),
  http.put("/api/secrets/:name", async ({ params, request }) => {
    const state = getMockState();
    const name = String(params.name);
    const body = (await request.json()) as { value: string };
    state.receivedSecrets[name] = body.value;
    const info: T.SecretInfo = { name: name as T.SecretInfo["name"], last4: body.value.slice(-4), status: "untested" };
    state.secrets = [...state.secrets.filter((s) => s.name !== name), info];
    return json(info);
  }),
  http.delete("/api/secrets/:name", ({ params }) => {
    const state = getMockState();
    state.secrets = state.secrets.map((s) => (s.name === params.name ? { ...s, last4: null, status: "untested" } : s));
    return new HttpResponse(null, { status: 204 });
  }),
  http.post("/api/export", () => json({ task_id: addTask("export", { document_id: 99 }).id }, 202)),
  http.post("/api/delete-everything", async ({ request }) => {
    const body = (await request.json()) as T.DeleteEverything;
    if (body.confirm !== "DELETE EVERYTHING") return json({ detail: "confirmation text does not match" }, 422);
    getMockState().deleted = true;
    return json({ task_id: addTask("delete_everything").id }, 202);
  }),
  http.get("/api/network-log", () => json(getMockState().networkLog)),
  http.get("/api/jobs", ({ request }) => {
    const url = new URL(request.url);
    const all = filterJobs(url);
    const page = Number(url.searchParams.get("page") ?? 1);
    const limit = Number(url.searchParams.get("limit") ?? 50);
    return json({ items: all.slice((page - 1) * limit, page * limit), total: all.length, page, limit });
  }),
  http.get("/api/jobs/:id", ({ params }) => {
    const job = getMockState().jobs.find((j) => j.job_id === params.id);
    return job ? json(job) : notFound();
  }),
  http.patch("/api/jobs/:id", async ({ params, request }) => {
    const state = getMockState();
    const body = (await request.json()) as T.JobPatch;
    if (body.status && !USER_STATUSES.includes(body.status)) return json({ detail: "status not allowed" }, 422);
    const index = state.jobs.findIndex((j) => j.job_id === params.id);
    if (index < 0) return notFound();
    const updated = { ...state.jobs[index]!, ...body } as T.Job;
    state.jobs = state.jobs.map((j, i) => (i === index ? updated : j));
    return json(updated);
  }),
  http.get("/api/jobs/:id/events", ({ params }) =>
    json([{ ...fixtures.statusEvent, job_id: params.id }]),
  ),
  http.get("/api/jobs/:id/activity", () => json([])),
  http.get("/api/jobs/:id/follow-up", ({ params }) => json(getMockState().followups[String(params.id)] ?? null)),
  http.put("/api/jobs/:id/follow-up", async ({ params, request }) => {
    const { contact_id, channel, due_at } = (await request.json()) as T.FollowUpSchedule;
    const id = String(params.id);
    const followup: T.FollowUp = { job_id: id, contact_id, channel, due_at, status: "scheduled", updated_at: new Date().toISOString() };
    getMockState().followups[id] = followup;
    return json(followup);
  }),
  http.patch("/api/jobs/:id/follow-up", async ({ params, request }) => {
    const id = String(params.id);
    const followup = getMockState().followups[id];
    if (!followup) return notFound();
    const { action } = (await request.json()) as T.FollowUpAction;
    const updated = { ...followup, status: action, updated_at: new Date().toISOString() };
    getMockState().followups[id] = updated;
    return json(updated);
  }),
  http.get("/api/sources/job-boards", () => json([{
    name: "Y Combinator Work at a Startup", group: "Worldwide", url: "https://example.test/jobs",
    scan: { name: "Y Combinator remote jobs", provider: "yc-jobs", kind: "careers_page",
      entry: { name: "Y Combinator remote jobs" }, location_policy: "remote_ok_if_region_allows" },
  }])),
  http.get("/api/jobs/:id/documents", () => json(getMockState().documents)),
  http.get("/api/documents/:id/download", ({ params }) => {
    const text = getMockState().documentText[Number(params.id)];
    return text === undefined
      ? notFound()
      : new HttpResponse(text, { headers: { "Content-Type": "text/plain; charset=utf-8", "X-Content-Type-Options": "nosniff" } });
  }),
  http.get("/api/jobs/:id/contacts", ({ params }) => json(getMockState().contacts.filter((c) => c.job_id === params.id))),
  http.post("/api/jobs/:id/contacts", async ({ params, request }) => {
    const body = (await request.json()) as T.ContactCreate;
    const state = getMockState();
    const contact: T.Contact = { ...fixtures.contact, ...body, id: state.contacts.length + 20, job_id: String(params.id), source: "manual" } as T.Contact;
    state.contacts = [...state.contacts, contact];
    return json(contact, 201);
  }),
  http.delete("/api/contacts/:id", ({ params }) => {
    const state = getMockState();
    state.contacts = state.contacts.filter((c) => c.id !== Number(params.id));
    return new HttpResponse(null, { status: 204 });
  }),
  http.get("/api/jobs/:id/scores", () => json([fixtures.score])),
  http.get("/api/jobs/:id/evaluation", () => json(fixtures.evaluation)),
  http.get("/api/profile", () => json(getMockState().profile)),
  http.put("/api/profile", async ({ request }) => {
    const state = getMockState();
    state.profile = { ...state.profile, ...((await request.json()) as T.ProfileUpdate), version: (state.profile.version ?? 1) + 1 };
    return json(state.profile);
  }),
  http.get("/api/templates", () => json([fixtures.template, { id: "other", name: "Other", description: "Describe the roles you want.", role_families: [], target_titles: [], include_keywords: [], exclude_keywords: [], rubric_weights: null }])),
  http.get("/api/wizard", () => json(getMockState().wizard)),
  http.put("/api/wizard", async ({ request }) => putWizard((await request.json()) as T.WizardState, addTask)),
  ...wizardHandlers(addTask),
  http.post("/api/cv/upload", () => {
    const state = getMockState();
    state.baseCv = { ...fixtures.baseCv };
    state.facts = [...state.facts, ...state.parsedFacts];
    state.parsedFacts = [];
    return json({ document_id: 2, task_id: addTask("parse_cv").id }, 202);
  }),
  http.get("/api/facts", () => json(getMockState().facts)),
  http.patch("/api/facts/:id", async ({ params, request }) => {
    const state = getMockState();
    const body = (await request.json()) as T.FactPatch;
    const fact = state.facts.find((f) => f.id === Number(params.id));
    if (!fact) return notFound();
    const updated = { ...fact, ...body, confirmed_at: body.status === "confirmed" ? nowIso() : fact.confirmed_at } as T.FactCard;
    state.facts = state.facts.map((f) => (f.id === fact.id ? updated : f));
    // _refresh_after_patch in the API: the first template is built when no fact is left to check.
    if (!state.facts.some((f) => f.status === "unverified")) bootstrapBaseCv(state);
    return json(updated);
  }),
  http.post("/api/facts/confirm-all", () => {
    const state = getMockState();
    const pending = state.facts.filter((f) => f.status === "unverified");
    state.facts = state.facts.map((f) => (f.status === "unverified" ? { ...f, status: "confirmed" } : f));
    bootstrapBaseCv(state);
    return json({ confirmed: pending.length });
  }),
  http.get("/api/cv/base", () => (getMockState().baseCv ? json(getMockState().baseCv) : notFound())),
  http.get("/api/jobs/:id/cv/diff", ({ params }) =>
    json({
      ...fixtures.cvDiff,
      job_id: params.id,
      changes: [
        ...(fixtures.cvDiff.changes ?? []),
        { slot_id: "exp1-b1", kind: "bullet", before: "Built models.", after: "Built ranking models serving 2M daily requests.", fact_ids: [] },
        { slot_id: "exp2-b1", kind: "bullet", before: "Led a team.", after: "Led a team of 5 engineers.", fact_ids: [4] },
      ],
    }),
  ),
  http.get("/api/jobs/:id/guard-report", ({ params }) =>
    params.id === "J-0042"
      ? json({
          ...fixtures.guardReport,
          ok: false,
          checks: [
            ...(fixtures.guardReport.checks ?? []),
            { code: "unsupported_metric", severity: "block", message: "The number 2M is not in your confirmed facts.", slot_id: "exp1-b1" },
          ],
        })
      : json({ ...fixtures.guardReport, checks: [] }),
  ),
  http.post("/api/jobs/:id/reviewed", ({ params }) => {
    const state = getMockState();
    const job = state.jobs.find((j) => j.job_id === params.id);
    if (!job) return notFound();
    const updated = { ...job, reviewed_at: nowIso() };
    state.jobs = state.jobs.map((j) => (j.job_id === job.job_id ? updated : j));
    return json(updated);
  }),
  http.get("/api/schedule", () => json(getMockState().schedule)),
  http.put("/api/schedule", async ({ request }) => {
    const state = getMockState();
    state.schedule = { ...state.schedule, ...((await request.json()) as T.ScheduleUpdate) };
    return json(state.schedule);
  }),
  http.get("/api/runs", () => json(getMockState().runs)),
  http.post("/api/runs", async ({ request }) => {
    const state = getMockState();
    const body = (await request.json()) as T.RunCreate;
    const run: T.RunSummary = { ...fixtures.runSummary, duration_s: null, counts: {}, summary: "Waiting to start.", id: state.runs.length + 20, trigger: "manual", dry_run: body.dry_run ?? false, status: "queued", started_at: null, finished_at: null };
    state.runs = [run, ...state.runs];
    return json(run, 202);
  }),
  http.get("/api/runs/:id/network", () => json([fixtures.runNetworkHost])),
  http.get("/api/runs/:id", ({ params }) => {
    const run = getMockState().runs.find((r) => r.id === Number(params.id));
    if (!run) return notFound();
    const active = run.status === "queued" || run.status === "running";
    const detail: T.RunDetail = { ...fixtures.runDetail, ...run, active };
    return json(run.status === "queued" ? { ...detail, stages: [], sources: [], sources_total: 0, reject_reasons: [], filtered_out: 0, ai: {} } : detail);
  }),
  http.get("/api/tasks/:id", ({ params }) => {
    const task = getMockState().tasks.find((t) => t.id === Number(params.id));
    return task ? json(task) : notFound();
  }),
  http.get("/api/usage", () => json(fixtures.usage)),
  http.get("/api/sources", () => json(getMockState().sources)),
  http.patch("/api/sources", async ({ request }) => {
    const state = getMockState();
    const body = (await request.json()) as T.SourcePatch;
    state.sources = state.sources.map((s) => (body.source_ids.includes(s.id) ? { ...s, enabled: body.enabled } : s));
    return json({ updated: body.source_ids.length });
  }),
  http.get("/api/sources/health", () => json(getMockState().sourceHealth)),
  http.get("/api/integrations/:name", ({ params }) => {
    const info = getMockState().integrations[String(params.name)];
    if (!info && params.name === "gmail") return json({ name: "gmail", config: { name: "gmail", enabled: false, sender_allowlist: [] }, status: "off" });
    return info ? json(info) : notFound();
  }),
  http.put("/api/integrations/:name", async ({ params, request }) => {
    const state = getMockState();
    const config = (await request.json()) as T.IntegrationInfo["config"];
    const info = { ...fixtures.integration, name: params.name, config, status: "ok" } as T.IntegrationInfo;
    state.integrations = { ...state.integrations, [String(params.name)]: info };
    if (params.name === "tiers") {
      const { name: _name, ...tiers } = config as T.TiersConfig;
      state.settings = { ...state.settings, sources_tiers: tiers };
    }
    return json(info);
  }),
  http.get("/api/ingest-tokens", () => json(getMockState().tokens)),
  http.post("/api/ingest-tokens", async ({ request }) => {
    const body = (await request.json()) as T.IngestTokenCreate;
    const state = getMockState();
    const info: T.IngestTokenInfo = { ...fixtures.ingestToken, id: state.tokens.length + 50, label: body.label, client: body.client };
    state.tokens = [...state.tokens, info];
    return json({ ...info, token: `jhp_${"a".repeat(43)}` }, 201);
  }),
  http.delete("/api/ingest-tokens/:id", ({ params }) => {
    const state = getMockState();
    state.tokens = state.tokens.filter((t) => t.id !== Number(params.id));
    return new HttpResponse(null, { status: 204 });
  }),
  http.post("/api/paste", () => json({ status: "queued", inbox_id: 1 }, 202)),
];
