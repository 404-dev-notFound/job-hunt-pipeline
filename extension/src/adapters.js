// Site adapters as DATA: which hosts they cover, how to read the job id from the URL and which selectors to try
// (first match wins, in order). They are best-effort descriptions of public page markup, NOT verified against the
// live sites (markup changes without notice): every adapter falls back to generic JSON-LD / Open Graph reading,
// and the saved fictional fixtures in tests/fixtures only prove the mechanism. Update selectors here, not in code.

export const ADAPTERS = [
  {
    id: "linkedin",
    source: "linkedin",
    hostSuffixes: ["linkedin.com"],
    jobIdPattern: "/jobs/view/(?:[^/?#]*-)?(\\d{6,15})",
    keepQuery: ["currentJobId"],
    jobIdQuery: "currentJobId",
    selectors: {
      title: ["h1.top-card-layout__title", ".job-details-jobs-unified-top-card__job-title h1", "h1.t-24", "h1"],
      company: [".topcard__org-name-link", ".job-details-jobs-unified-top-card__company-name a",
        ".job-details-jobs-unified-top-card__company-name", ".topcard__flavor:first-child"],
      location: [".topcard__flavor--bullet", ".job-details-jobs-unified-top-card__bullet",
        ".job-details-jobs-unified-top-card__primary-description-container"],
      description: [".show-more-less-html__markup", ".jobs-description__content", "#job-details", ".description__text"],
      posted: [".posted-time-ago__text"],
      salary: [".salary.compensation__salary", ".compensation__salary"],
    },
  },
  {
    id: "indeed",
    source: "indeed",
    hostSuffixes: ["indeed.com"],
    jobIdPattern: "[?&]jk=([0-9a-f]{16})",
    keepQuery: ["jk", "vjk"],
    selectors: {
      title: ["h1[data-testid='jobsearch-JobInfoHeader-title']", "h1.jobsearch-JobInfoHeader-title", "h1"],
      company: ["[data-testid='inlineHeader-companyName']", "[data-company-name='true']", ".jobsearch-InlineCompanyRating-companyHeader"],
      location: ["[data-testid='inlineHeader-companyLocation']", "[data-testid='job-location']"],
      description: ["#jobDescriptionText", ".jobsearch-JobComponent-description"],
      posted: [],
      salary: ["#salaryInfoAndJobType", "[data-testid='jobsearch-OtherJobDetailsContainer']"],
    },
  },
  {
    id: "wellfound",
    source: "wellfound",
    hostSuffixes: ["wellfound.com"],
    jobIdPattern: "/jobs/(\\d{4,12})",
    keepQuery: [],
    selectors: {
      title: ["h1"],
      company: ["a[href^='/company/'] h2", "a[href^='/company/']", "[data-test='StartupHeader'] a"],
      location: ["[data-test='JobHeader-location']", "[class*='location']"],
      description: ["[data-test='JobDescription']", "[class*='description']", "main"],
      posted: [],
      salary: ["[data-test='JobHeader-compensation']", "[class*='compensation']"],
    },
  },
  {
    id: "hiringcafe",
    source: "hiringcafe",
    hostSuffixes: ["hiring.cafe", "hiringcafe.com"],
    jobIdPattern: "/(?:viewjob|job)/([A-Za-z0-9_-]{6,40})",
    keepQuery: [],
    selectors: {
      title: ["h1"],
      company: ["[data-testid='company-name']", "a[href*='/company/']"],
      location: ["[data-testid='job-location']"],
      description: ["[data-testid='job-description']", "article", "main"],
      posted: [],
      salary: [],
    },
  },
];

// Used when no adapter matches the host: generic reading only (JSON-LD, Open Graph, headings).
export const GENERIC = {
  id: "generic",
  source: "other",
  hostSuffixes: [],
  jobIdPattern: null,
  // Generic sites often identify the job only by a query parameter (?id=123, ?gh_jid=...): keep those, drop tracking.
  keepQuery: ["id", "jobid", "job_id", "jid", "gh_jid", "req", "reqid", "req_id", "requisition", "requisitionid", "position",
    "positionid", "posting", "postingid", "vacancy", "vacancyid", "opening", "openingid"],
  selectors: { title: ["h1"], company: [], location: [], description: ["main", "article"], posted: [], salary: [] },
};

export function hostMatches(host, suffixes) {
  const h = String(host || "").toLowerCase();
  return suffixes.some((suffix) => h === suffix || h.endsWith("." + suffix));
}

export function pickAdapter(url) {
  let host = "";
  try {
    host = new URL(url).hostname;
  } catch {
    return GENERIC;
  }
  return ADAPTERS.find((adapter) => hostMatches(host, adapter.hostSuffixes)) ?? GENERIC;
}

export function jobIdFromUrl(adapter, url) {
  if (!adapter.jobIdPattern) return null;
  try {
    const parsed = new URL(url);
    const match = new RegExp(adapter.jobIdPattern).exec(parsed.pathname + parsed.search);
    if (match) return match[1].slice(0, 200);
    if (adapter.jobIdQuery) {
      const fromQuery = parsed.searchParams.get(adapter.jobIdQuery);
      if (fromQuery && /^[0-9]{6,15}$/.test(fromQuery)) return fromQuery;
    }
  } catch {
    return null;
  }
  return null;
}

// The page URL sent to the app: https only, no fragment, and only the query parameters the adapter needs.
export function canonicalPageUrl(adapter, url) {
  let parsed;
  try {
    parsed = new URL(url);
  } catch {
    return null;
  }
  if (parsed.protocol !== "https:" || parsed.username || parsed.password) return null;
  const wanted = new Set(adapter.keepQuery.map((key) => key.toLowerCase()));
  const kept = new URLSearchParams();
  for (const [key, value] of parsed.searchParams) {
    if (wanted.has(key.toLowerCase()) && value.length <= 100 && kept.size < 3) kept.set(key, value);
  }
  parsed.search = kept.toString();
  parsed.hash = "";
  return parsed.toString();
}
