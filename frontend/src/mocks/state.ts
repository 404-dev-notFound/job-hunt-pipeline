// In-memory backend used by the MSW handlers (tests and `npm run dev:mock`). Synthetic data only.
import type * as T from "@/api/generated/types";
import { fixtures } from "./fixtures";

type Job = T.Job;
export interface MockState {
  jobs: Job[];
  settings: T.Settings;
  secrets: T.SecretInfo[];
  facts: T.FactCard[];
  /** Facts the fake CV parser finds on the next upload. */
  parsedFacts: T.FactCard[];
  baseCv: T.BaseCvInfo | null;
  contacts: T.Contact[];
  followups: Record<string, T.FollowUp>;
  documents: T.DocumentInfo[];
  documentText: Record<number, string>;
  schedule: T.Schedule;
  runs: T.RunSummary[];
  tasks: T.Task[];
  sources: T.Source[];
  sourceHealth: T.SourceHealth[];
  integrations: Record<string, T.IntegrationInfo>;
  tokens: T.IngestTokenInfo[];
  wizard: T.WizardState;
  profile: T.Profile;
  networkLog: T.NetworkLogEntry[];
  /** Secret values accepted by PUT /api/secrets; never returned, kept so tests can prove they are not echoed. */
  receivedSecrets: Record<string, string>;
  deleted: boolean;
  sessionOpen: boolean;
  requests: Array<{ method: string; path: string; headers: Record<string, string> }>;
}

const COMPANIES = ["Acme Example Ltd", "Globex Example", "Initech Example", "Umbrella Example", "Hooli Example", "Stark Example"];
const ROLES = ["Machine Learning Engineer", "Applied Scientist", "Data Engineer", "AI Engineer", "Research Engineer", "Platform Engineer"];
const STATUS_CYCLE: T.Job["status"][] = [
  "Ready to review", "Ready to review", "Applied", "Interview", "Queued", "Needs scoring", "Below threshold",
  "Skipped", "Rejected", "Offer", "Ready to review", "Applied",
];

function makeJobs(): Job[] {
  const jobs: Job[] = [{ ...fixtures.job }];
  for (let i = 1; i < 14; i += 1) {
    const status = STATUS_CYCLE[i % STATUS_CYCLE.length]!;
    jobs.push({
      ...fixtures.job,
      job_id: `J-${String(42 + i).padStart(4, "0")}`,
      status,
      company: COMPANIES[i % COMPANIES.length],
      role: ROLES[(i + Math.floor(i / 6)) % ROLES.length],
      location: i % 3 === 0 ? "Remote" : "Dubai",
      work_mode: i % 3 === 0 ? "remote" : "hybrid",
      url: `https://jobs.example.com/${i}`,
      apply_url: `https://jobs.example.com/${i}/apply`,
      score_5: status === "Needs scoring" ? null : Math.round((3 + ((i * 7) % 20) / 10) * 10) / 10,
      fit_summary: status === "Needs scoring" ? null : "Synthetic fit summary for testing.",
      created_at: `2026-12-0${(i % 8) + 1}T09:35:00Z`,
      applied_at: status === "Applied" ? "2026-12-08T10:00:00Z" : null,
    });
  }
  return jobs;
}

export function freshState(): MockState {
  const doc = (id: number, kind: T.DocumentInfo["kind"], file_name: string, mime: string): T.DocumentInfo => ({
    ...fixtures.document, id, kind, file_name, mime, size: 2048,
  });
  return {
    jobs: makeJobs(),
    settings: structuredClone(fixtures.settings),
    secrets: [
      { ...fixtures.secret },
      { name: "ai:gemini", last4: null, status: "untested" },
      { name: "apollo", last4: null, status: "untested" },
    ],
    facts: [
      { ...fixtures.fact },
      { ...fixtures.fact, id: 4, kind: "experience", data: { employer: "Example Labs", title: "ML Engineer" }, source_quote: "ML Engineer, Example Labs", status: "unverified" },
    ],
    parsedFacts: [],
    baseCv: { ...fixtures.baseCv },
    contacts: [{ ...fixtures.contact }],
    followups: {},
    documents: [
      doc(14, "tailored_pdf", "Alex_Example_Acme_ML_Engineer.pdf", "application/pdf"),
      doc(13, "tailored_tex", "Alex_Example_Acme_ML_Engineer.tex", "application/x-tex"),
      doc(15, "answers_md", "answers.md", "text/markdown"),
      doc(16, "outreach_md", "outreach.md", "text/markdown"),
    ],
    documentText: {
      15: "Why this role?\nI build ranking models and would like to apply that here.",
      16: "Subject: Question about the ML role\n\nHello Sam,\n\n<script>alert('posting text stays text')</script>\n\nThank you.",
    },
    schedule: structuredClone(fixtures.schedule),
    runs: [{ ...fixtures.runSummary }, { ...fixtures.runSummary, id: 11, summary: "Read 100 postings from 2 sources. 4 became new jobs.", status: "partial", started_at: "2026-12-08T05:30:02Z", counts: { scanned: 100, new: 4, prepared: 1 } }],
    tasks: [],
    sources: [
      { ...fixtures.source },
      { ...fixtures.source, id: 8, seed_id: "globex-example", name: "Globex Example", enabled: false, scrape_status: "blocked" },
    ],
    sourceHealth: [{ ...fixtures.sourceHealth }, { ...fixtures.sourceHealth, source_id: 8, name: "Globex Example", enabled: false, status: "blocked", fail_count: 2 }],
    integrations: { tiers: { ...fixtures.integration, name: "tiers", config: { name: "tiers", ...fixtures.settings.sources_tiers } } },
    tokens: [{ ...fixtures.ingestToken }],
    wizard: structuredClone(fixtures.wizard),
    profile: structuredClone(fixtures.profile),
    networkLog: [
      { ...fixtures.networkLog },
      { ...fixtures.networkLog, ts: "2026-12-09T09:01:00Z", component: "worker", host: "api.example.com", purpose: "ai", bytes: 5120 },
    ],
    receivedSecrets: {},
    deleted: false,
    sessionOpen: false,
    requests: [],
  };
}

let state = freshState();
export const getMockState = (): MockState => state;
export const resetMockState = (): void => {
  state = freshState();
};

/** The state right after `docker compose up`: nothing saved, no key, no CV, only the shipped sources. */
export function startFreshInstall(): MockState {
  const { settings, facts } = state;
  const unreviewed = facts.map((fact) => ({ ...fact, status: "unverified" as const, confirmed_at: null }));
  Object.assign(state, {
    jobs: [], secrets: [], facts: [], parsedFacts: unreviewed, baseCv: null, runs: [], tasks: [],
    settings: { ...settings, privacy_ack_version: null, ack_at: null, wizard: { step: 0, completed_steps: [], data: {} }, ai: { ...settings.ai, status: "untested" } },
    wizard: { step: 0, completed_steps: [], data: {} },
    profile: { version: 1, target_titles: [], target_locations: [], template_id: null },
    schedule: { ...state.schedule, enabled: false, last_run_at: null, next_run_at: null },
  } satisfies Partial<MockState>);
  return state;
}
