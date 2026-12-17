// Saved, trimmed, fictional provider responses. Company names are invented, hosts are the real ATS
// API hosts (the providers pin them) but every tenant slug and posting is made up.

const POSTED = "2026-12-07T08:00:00.000Z";

export const GREENHOUSE = {
  entry: { name: "Acme Example Ltd", careers_url: "https://job-boards.greenhouse.io/acme-example" },
  routes: [[/boards-api\.greenhouse\.io\/v1\/boards\/acme-example\/jobs/, {
    jobs: [
      { id: 1042, title: "Machine Learning Engineer", absolute_url: "https://job-boards.greenhouse.io/acme-example/jobs/1042", location: { name: "Dubai, United Arab Emirates" }, updated_at: POSTED, first_published: POSTED, requisition_id: "REQ-1042", content: "&lt;p&gt;Build and ship ranking models.&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Python&lt;/li&gt;&lt;/ul&gt;", offices: [{ name: "Dubai" }] },
      { id: 1043, title: "Data Engineer", absolute_url: "https://job-boards.greenhouse.io/acme-example/jobs/1043", location: { name: "Remote" }, first_published: POSTED, content: "" },
    ],
  }]],
  expect: { count: 2, first: { title: "Machine Learning Engineer", url: "https://job-boards.greenhouse.io/acme-example/jobs/1042", company: "Acme Example Ltd", listing: ["greenhouse", "acme-example", "1042"] } },
};

export const LEVER = {
  entry: { name: "Acme Example Ltd", careers_url: "https://jobs.lever.co/acme-example" },
  routes: [[/api\.lever\.co\/v0\/postings\/acme-example/, [
    { id: "a1b2c3", text: "Data Scientist", hostedUrl: "https://jobs.lever.co/acme-example/a1b2c3", applyUrl: "https://jobs.lever.co/acme-example/a1b2c3/apply", categories: { location: "Dubai", allLocations: ["Dubai"], commitment: "Full-time" }, workplaceType: "hybrid", createdAt: Date.parse(POSTED), descriptionPlain: "Model churn and ship forecasts.", country: "AE", salaryRange: { currency: "AED", interval: "per-month-salary", min: 25000, max: 32000 } },
  ]]],
  expect: { count: 1, first: { title: "Data Scientist", url: "https://jobs.lever.co/acme-example/a1b2c3", workplaceType: "hybrid", country: "AE", listing: ["lever", "acme-example", "a1b2c3"] } },
};

export const ASHBY = {
  entry: { name: "Acme Example Ltd", careers_url: "https://jobs.ashbyhq.com/acme-example" },
  routes: [[/api\.ashbyhq\.com\/posting-api\/job-board\/acme-example/, {
    jobs: [{ id: "6f1c0a52-0c1e-4f7e-8a59-1c2d3e4f5a6b", title: "Applied Scientist", jobUrl: "https://jobs.ashbyhq.com/acme-example/6f1c0a52-0c1e-4f7e-8a59-1c2d3e4f5a6b", location: "Abu Dhabi", isRemote: false, workplaceType: "Hybrid", publishedAt: POSTED, descriptionPlain: "Research and ship.", address: { postalAddress: { addressLocality: "Abu Dhabi", addressCountry: "United Arab Emirates" } } }],
  }]],
  expect: { count: 1, first: { title: "Applied Scientist", workplaceType: "hybrid", listing: ["ashby", "acme-example", "6f1c0a52-0c1e-4f7e-8a59-1c2d3e4f5a6b"] } },
};

export const WORKABLE = {
  entry: { name: "Acme Example Ltd", careers_url: "https://apply.workable.com/acme-example/" },
  routes: [[/apply\.workable\.com\/api\/v1\/widget\/accounts\/acme-example/, {
    jobs: [{ title: "Analytics Engineer", shortcode: "ABC123", shortlink: "https://apply.workable.com/j/ABC123", url: "https://apply.workable.com/j/ABC123", city: "Dubai", country: "United Arab Emirates", published_on: "2026-12-05", description: "<p>Own the warehouse.</p>" }],
  }]],
  expect: { count: 1, first: { title: "Analytics Engineer", url: "https://apply.workable.com/j/ABC123" } },
};

export const SMARTRECRUITERS = {
  entry: { name: "Acme Example Ltd", careers_url: "https://jobs.smartrecruiters.com/AcmeExample" },
  routes: [[/api\.smartrecruiters\.com\/v1\/companies\/AcmeExample\/postings\?/, {
    offset: 0, limit: 100, totalFound: 1,
    content: [{ id: "744000012345678", uuid: "11111111-2222-3333-4444-555555555555", name: "Platform Engineer", location: { city: "Dubai", country: "ae", remote: false }, releasedDate: POSTED, company: { identifier: "AcmeExample", name: "Acme Example Ltd" }, ref: "https://api.smartrecruiters.com/v1/companies/AcmeExample/postings/744000012345678" }],
  }]],
  expect: { count: 1, first: { title: "Platform Engineer", listing: ["smartrecruiters", "AcmeExample", "744000012345678"] } },
};

export const TEAMTAILOR = {
  entry: { name: "Acme Example Ltd", careers_url: "https://acme-example.teamtailor.com/jobs" },
  routes: [[/acme-example\.teamtailor\.com\/jobs\.rss/, `<?xml version="1.0"?><rss xmlns:tt="https://teamtailor.com/locations" version="2.0"><channel>
<item><title>Backend Engineer</title><link>https://acme-example.teamtailor.com/jobs/1-backend-engineer</link><pubDate>Mon, 07 Dec 2026 08:00:00 +0000</pubDate><remoteStatus>hybrid</remoteStatus><description>Build services.</description><tt:locations><tt:location><tt:city>Dubai</tt:city><tt:country>United Arab Emirates</tt:country></tt:location></tt:locations></item>
</channel></rss>`]],
  expect: { count: 1, first: { title: "Backend Engineer", url: "https://acme-example.teamtailor.com/jobs/1-backend-engineer" } },
};

export const RECRUITEE = {
  entry: { name: "Acme Example Ltd", careers_url: "https://acme-example.recruitee.com" },
  routes: [[/acme-example\.recruitee\.com\/api\/offers/, {
    offers: [{ id: 99, guid: "g-99", title: "Computer Vision Engineer", careers_url: "https://acme-example.recruitee.com/o/computer-vision-engineer", location: "Dubai, United Arab Emirates", city: "Dubai", country_code: "AE", created_at: "2026-12-04 10:00:00 UTC", description: "<p>Cameras.</p>", remote: false, status: "published" }],
  }]],
  expect: { count: 1, first: { title: "Computer Vision Engineer", url: "https://acme-example.recruitee.com/o/computer-vision-engineer" } },
};

export const PINPOINT = {
  entry: { name: "Acme Example Ltd", careers_url: "https://acme-example.pinpointhq.com" },
  routes: [[/acme-example\.pinpointhq\.com\/postings\.json/, {
    data: [{ id: "5", title: "NLP Engineer", url: "https://acme-example.pinpointhq.com/en/postings/5", location: { name: "Dubai", city: "Dubai", province: "Dubai" }, description: "<p>Text.</p>" }],
  }]],
  expect: { count: 1, first: { title: "NLP Engineer", url: "https://acme-example.pinpointhq.com/en/postings/5" } },
};

export const AMAZON = {
  entry: { name: "Amazon", provider: "amazon", amazon: { normalized_country_code: ["ARE"], base_query: "machine learning" } },
  routes: [[/amazon\.jobs\/en\/search\.json/, { hits: 1, jobs: [{ title: " Applied Scientist ", job_path: "/en/jobs/3000001/applied-scientist", normalized_location: "Dubai, Dubai, ARE", posted_date: "December  1, 2026", company_name: "Amazon" }] }]],
  expect: { count: 1, first: { title: "Applied Scientist", url: "https://www.amazon.jobs/en/jobs/3000001/applied-scientist" } },
};

export const SIMPLE = { greenhouse: GREENHOUSE, lever: LEVER, ashby: ASHBY, workable: WORKABLE, smartrecruiters: SMARTRECRUITERS, teamtailor: TEAMTAILOR, recruitee: RECRUITEE, pinpoint: PINPOINT, amazon: AMAZON };

// --- config-driven sources (explicit provider id; everything below is a made-up example.* site) ---

export const RSS = {
  entry: { name: "Example Recruiters", careers_url: "https://www.example.com/careers/", rss: { url: "https://www.example.com/careers/feed/" } },
  routes: [[/www\.example\.com\/careers\/feed\//, `<?xml version="1.0"?><rss version="2.0" xmlns:job_listing="https://example.com/jl"><channel><title>Jobs</title>
<item><title>Data Analyst &amp; Reporting</title><link>https://www.example.com/jobs/data-analyst/</link><pubDate>Mon, 07 Dec 2026 08:00:00 +0000</pubDate><job_listing:location>Dubai, UAE</job_listing:location><description>Dashboards.</description></item>
<item><title>Offsite</title><link>https://evil.example.org/jobs/1</link><pubDate>Mon, 07 Dec 2026 08:00:00 +0000</pubDate></item>
</channel></rss>`]],
  expect: { count: 1, first: { title: "Data Analyst & Reporting", url: "https://www.example.com/jobs/data-analyst/", location: "Dubai, UAE" } },
};

export const JSON_API = {
  entry: { name: "Example Staffing", careers_url: "https://www.example.com/en-ae/jobs", json_api: { url: "https://www.example.com/api/jobs/search", list: "results", title: "{title}", link: "https://www.example.com/job/{slug}", location: "{city}, {country}", date: "{published_at}", company: "{client}" } },
  routes: [[/www\.example\.com\/api\/jobs\/search/, { results: [{ title: "ML Platform Engineer", slug: "ml-platform-engineer-77", city: "Dubai", country: "UAE", published_at: "2026-12-06T09:00:00Z", client: "Example Client" }, { title: "No link", slug: "" }] }]],
  expect: { count: 1, first: { title: "ML Platform Engineer", url: "https://www.example.com/job/ml-platform-engineer-77", company: "Example Client", location: "Dubai, UAE" } },
};

export const HTML_LIST = {
  entry: { name: "Example Careers", careers_url: "https://www.example.org/jobs", html_list: { item: "li.job", title: ".t a", link: ".t a", location: ".loc", link_pattern: "/jobs/" } },
  routes: [[/www\.example\.org\/jobs/, `<html><body><ul><li class="job"><span class="t"><a href="/jobs/ai-engineer-12">AI Engineer</a></span><span class="loc">Abu Dhabi</span></li><li class="job"><span class="t"><a href="/jobs/analyst-13">Analyst</a></span><span class="loc">Dubai</span></li></ul></body></html>`]],
  expect: { count: 2, first: { title: "AI Engineer", url: "https://www.example.org/jobs/ai-engineer-12", location: "Abu Dhabi" } },
};

const hnComment = (id, text) => ({ id, created_at: "2026-12-01T16:00:00Z", text });
export const HN = {
  entry: { name: "HN Who is hiring", provider: "hn-whoishiring" },
  routes: [
    [/hn\.algolia\.com\/api\/v1\/search_by_date/, { hits: [{ objectID: "40000000", title: "Ask HN: Who is hiring? (December 2026)", created_at: "2026-12-01T15:00:00Z" }] }],
    [/hn\.algolia\.com\/api\/v1\/items\/40000000/, { id: 40000000, children: [
      hnComment(40000001, "Example Robotics | ML Engineer | REMOTE (worldwide) | Full-time<p>We train perception models. Apply at <a href=\"https://example-robotics.example.org/careers/ml-engineer\">careers</a> or mail jobs@example-robotics.example.org"),
      hnComment(40000002, "Acme US | Data Scientist | Remote (US only) | Full-time<p>Apply at https://acme-us.example.net/jobs/ds"),
      hnComment(40000003, "Onsite Co | Platform Engineer | New York | Full-time<p>https://onsite.example.com/careers/platform"),
    ] }],
  ],
  expect: { count: 2, first: { title: "ML Engineer", url: "https://example-robotics.example.org/careers/ml-engineer", company: "Example Robotics" } },
};

const ycPage = (postings) => `<html><body><div id="app" data-page="${JSON.stringify({ component: "WaasJobsPage", props: { jobPostings: postings } }).replaceAll("&", "&amp;").replaceAll('"', "&quot;")}"></div></body></html>`;
export const YC = {
  entry: { name: "YC Jobs", provider: "yc-jobs", careers_url: "https://www.ycombinator.com/jobs", yc_jobs: { pages: ["/jobs/location/remote"] } },
  routes: [[/www\.ycombinator\.com\/jobs\/location\/remote/, ycPage([
    { url: "/companies/example-labs/jobs/a1b2c3", title: "Founding AI Engineer", companyName: "Example Labs", location: "Remote (US or Canada)", visa: "US citizen/visa only" },
    { url: "/companies/example-health/jobs/z9y8x7", title: "Data Scientist", companyName: "Example Health", location: "Remote", visa: "Will sponsor" },
    { url: "https://evil.example.org/x", title: "Offsite", companyName: "Evil", location: "Remote" },
  ])]],
  expect: { count: 2, first: { title: "Founding AI Engineer", url: "https://www.ycombinator.com/companies/example-labs/jobs/a1b2c3", company: "Example Labs" } },
};

export const CONFIG_DRIVEN = { rss: RSS, "json-api": JSON_API, "html-list": HTML_LIST, "hn-whoishiring": HN, "yc-jobs": YC };

// --- heavier boards: multi-step, HTML or opaque JSON shapes ---

export const WORKDAY = {
  entry: { name: "Acme Example Ltd", careers_url: "https://acme.wd3.myworkdayjobs.com/en-US/External", workday_locations: [] },
  routes: [["POST https://acme.wd3.myworkdayjobs.com/wday/cxs/acme/External/jobs", {
    total: 1, facets: [],
    jobPostings: [{ title: "Senior Data Scientist", externalPath: "/job/Dubai-UAE/Senior-Data-Scientist_R-1001", locationsText: "Dubai, United Arab Emirates", postedOn: "Posted Today", bulletFields: ["R-1001"] }],
  }]],
  expect: { count: 1, first: { title: "Senior Data Scientist", url: "https://acme.wd3.myworkdayjobs.com/External/job/Dubai-UAE/Senior-Data-Scientist_R-1001", requisitionId: "R-1001" } },
};

export const ORACLECLOUD = {
  entry: { name: "Acme Example Ltd", careers_url: "https://acme.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1" },
  routes: [[/acme\.fa\.us2\.oraclecloud\.com\/hcmRestApi\/resources\/latest\/recruitingCEJobRequisitions/, {
    items: [{ TotalJobsCount: 1, requisitionList: [{ Id: "300001", Title: "Cloud Data Engineer", PrimaryLocation: "Abu Dhabi, United Arab Emirates", WorkplaceTypeCode: "ORA_HYBRID", PostedDate: "2026-12-03", ShortDescriptionStr: "Pipelines &amp; platforms." }] }],
  }]],
  expect: { count: 1, first: { title: "Cloud Data Engineer", url: "https://acme.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/300001" } },
};

export const PHENOM = {
  entry: { name: "Acme Example Ltd", careers_url: "https://careers.example.com/global/en/search-results", phenom: { urlPrefix: "global/en" } },
  routes: [["POST https://careers.example.com/widgets", { refineSearch: { totalHits: 1, data: { jobs: [{ jobId: "R2026-77", title: "AI Solutions Architect", city: "Dubai", country: "United Arab Emirates", postedDate: "2026-12-02T00:00:00.000+0000" }] } } }]],
  expect: { count: 1, first: { title: "AI Solutions Architect", url: "https://careers.example.com/global/en/job/R2026-77/AI-Solutions-Architect" } },
};

export const GOOGLE = {
  entry: { name: "Example Search Co", google: { location: "United Arab Emirates", queries: ["machine learning"] }, max_pages: 1 },
  routes: [[/www\.google\.com\/about\/careers\/applications\/jobs\/results\//, `<html><body><ul>
<li><a href="jobs/results/123456789-machine-learning-engineer?q=ml" aria-label="Learn more about Machine Learning Engineer"></a><h3>Machine Learning Engineer</h3><p class="l103df">Example Search Co</p><span>Dubai, United Arab Emirates</span></li>
</ul></body></html>`]],
  expect: { count: 1, first: { title: "Machine Learning Engineer", url: "https://www.google.com/about/careers/applications/jobs/results/123456789-machine-learning-engineer" } },
};

export const AVATURE = {
  entry: { name: "Acme Example Ltd", careers_url: "https://acme.avature.net/careers/SearchJobs", max_pages: 1 },
  routes: [[/acme\.avature\.net\/careers\/SearchJobs/, `<html><body><article class="article article--result"><h3 class="article__header__text__title"><a href="https://acme.avature.net/careers/JobDetail/ML-Engineer/5001">ML Engineer</a></h3><span class="list-item-location">Dubai</span><span>Posted 02-Dec-2026</span></article></body></html>`]],
  expect: { count: 1, first: { title: "ML Engineer", url: "https://acme.avature.net/careers/JobDetail/ML-Engineer/5001", location: "Dubai" } },
};

export const EIGHTFOLD = {
  entry: { name: "Acme Example Ltd", careers_url: "https://acme.eightfold.ai/careers", domain: "acme.example.com", max_pages: 1 },
  routes: [[/acme\.eightfold\.ai\/api\/apply\/v2\/jobs/, { count: 1, positions: [{ id: 9001, name: "Research Engineer", canonicalPositionUrl: "https://acme.eightfold.ai/careers/job/9001", location: "Abu Dhabi, United Arab Emirates", t_create: 1764720000, display_job_id: "R-9001" }] }]],
  expect: { count: 1, first: { title: "Research Engineer", url: "https://acme.eightfold.ai/careers/job/9001" } },
};

export const RADANCY = {
  entry: { name: "Acme Example Ltd", careers_url: "https://jobs.example.net/en/search-jobs", max_pages: 1 },
  routes: [[/jobs\.example\.net\/en\/search-jobs/, { results: `<section data-total-results="1" data-total-pages="1"><ul><li class="search-results-list__item"><a class="search-results-list__job-link" data-job-id="7001" href="/en/job/dubai/data-analyst/123/7001"><h2>Data Analyst</h2></a><span class="search-results-list__job-info--location"><span>Dubai, United Arab Emirates</span></span></li></ul></section>` }]],
  expect: { count: 1, first: { title: "Data Analyst", url: "https://jobs.example.net/en/job/dubai/data-analyst/123/7001" } },
};

export const SUCCESSFACTORS = {
  entry: { name: "Acme Example Ltd", careers_url: "https://careers.example.org/search/", max_pages: 1 },
  routes: [[/careers\.example\.org\/tile-search-results\//, `<ul><li class="job-tile job-id-5551 x" data-url="/job/Dubai-Analyst-Dubai/5551-en_US/"><a class="jobTitle-link" href="/job/x">Business Analyst</a><div id="job-5551-section-city-value">Dubai</div></li></ul>`]],
  expect: { count: 1, first: { title: "Business Analyst" } },
};

export const HEAVY = { workday: WORKDAY, oraclecloud: ORACLECLOUD, phenom: PHENOM, google: GOOGLE, avature: AVATURE, eightfold: EIGHTFOLD, radancy: RADANCY, successfactors: SUCCESSFACTORS };
