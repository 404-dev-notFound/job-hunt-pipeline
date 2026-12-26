// Which requests count as one host. No dependencies: the transport paces by this key and the scan budgets count by it.

/**
 * Multi-tenant ATS and career-site platforms: every tenant is a subdomain of one shared infrastructure, so they
 * are paced together (politeness: the platform sees one client, not one per tenant).
 */
const SHARED_PLATFORM_SUFFIXES = [
  "teamtailor.com", "recruitee.com", "pinpointhq.com", "oraclecloud.com", "myworkdayjobs.com", "myworkdaysite.com", "greenhouse.io",
  "lever.co", "ashbyhq.com", "smartrecruiters.com", "workable.com", "successfactors.com", "successfactors.eu", "jobs2web.com",
  "avature.net", "eightfold.ai",
];

/** The key one request is paced under: a shared platform's suffix, else the hostname itself. */
export function paceKeyFor(hostname) {
  const host = String(hostname).toLowerCase().replace(/\.$/, "");
  for (const suffix of SHARED_PLATFORM_SUFFIXES) if (host === suffix || host.endsWith(`.${suffix}`)) return suffix;
  return host;
}
