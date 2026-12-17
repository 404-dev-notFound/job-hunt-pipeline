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
