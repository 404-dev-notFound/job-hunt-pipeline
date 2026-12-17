// Honest, identifiable scanner User-Agent. No browser impersonation anywhere in this package.
// Derived from career-ops (c) Santiago Fernández de Valderrama, MIT (user-agent.mjs), reduced to one identity.

export const PRODUCT_TOKEN = "JobHuntPipeline-Scanner";
export const USER_AGENT = `${PRODUCT_TOKEN}/1.0 (+https://github.com/404-dev-notFound/job-hunt-pipeline)`;
/** Providers that used a browser-like UA in upstream get the honest one instead. */
export const BROWSER_LIKE_USER_AGENT = USER_AGENT;
export const MACOS_BROWSER_LIKE_USER_AGENT = USER_AGENT;
