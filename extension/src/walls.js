// Wall detection as DATA. A wall is a login page, a CAPTCHA, a "verify you are human" interstitial or a block page.
// On any hit the extension reads NOTHING more from the page, clicks nothing, solves nothing and only reports.
// Patterns are proposals (not verified against current markup); extend them here without touching code.

export const WALL_RULES = {
  urlPatterns: [
    { wall: "login", pattern: "/(?:uas/)?login(?:[/?#]|$)|/signin|/sign-in|/authwall|/checkpoint/|/account/login|secure\\.indeed\\.com/auth|/auth/" },
    { wall: "human_check", pattern: "/cdn-cgi/challenge|/captcha|/verify|/sorry/" },
  ],
  titlePatterns: [
    { wall: "human_check", pattern: "just a moment|verify you are human|are you a robot|security check|attention required|access denied|unusual traffic" },
    { wall: "login", pattern: "^sign in|^log in|^login\\b|sign in to continue|join linkedin|authwall" },
    { wall: "blocked", pattern: "^403\\b|^429\\b|forbidden|too many requests|request blocked" },
  ],
  textPatterns: [
    { wall: "human_check", pattern: "verify you are human|checking if the site connection is secure|confirm you are not a robot|enable javascript and cookies to continue" },
    { wall: "captcha", pattern: "solve the (?:puzzle|captcha)|select all images|i'm not a robot" },
    { wall: "login", pattern: "sign in to (?:view|see|continue)|log in to (?:view|see|continue)|please log in|create a free account to" },
  ],
  frameAndScriptHosts: [
    { wall: "captcha", pattern: "captcha-delivery\\.com|geo\\.captcha-delivery\\.com|hcaptcha\\.com|google\\.com/recaptcha|recaptcha\\.net|challenges\\.cloudflare\\.com" },
  ],
  minDescriptionChars: 200,
};

function firstMatch(rules, text) {
  for (const rule of rules) {
    if (new RegExp(rule.pattern, "i").test(text)) return rule.wall;
  }
  return null;
}

// `page` = {url, title, bodyHead, hasPasswordField, resourceHosts[]} as collected by extractPage (visible data only).
// `requestedUrl` is the URL the user was on when they clicked; a different path now means a redirect (to a wall).
export function detectWall(page, rules = WALL_RULES) {
  const url = String(page.url || "");
  const title = String(page.title || "");
  const body = String(page.bodyHead || "").slice(0, 2000);
  const checks = [
    [firstMatch(rules.frameAndScriptHosts, (page.resourceHosts || []).join(" ")), "embedded challenge: " + (page.resourceHosts || []).slice(0, 3).join(", ")],
    [firstMatch(rules.urlPatterns, url), "url: " + safePath(url)],
    [firstMatch(rules.titlePatterns, title), "title: " + title.slice(0, 120)],
    [page.hasPasswordField ? "login" : null, "page has a password field"],
    [firstMatch(rules.textPatterns, body), "page text matches a wall phrase"],
  ];
  for (const [wall, evidence] of checks) {
    if (wall) return { wall, evidence: evidence.slice(0, 300) };
  }
  return null;
}

function safePath(url) {
  try {
    const parsed = new URL(url);
    return parsed.hostname + parsed.pathname;
  } catch {
    return "";
  }
}
