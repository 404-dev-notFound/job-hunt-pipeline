/* Job Hunt Dashboard – reads /api/data (the Excel tracker) and saves edits back via /api/jobs/<id>. */
"use strict";

const POLL_MS = 20000;
const RETRY_MS = 15000;
const PENDING_KEY = "jobDashboard.pending";
const THEME_KEY = "jobDashboard.theme";
const CLOSED = new Set(["Skipped", "Rejected"]);

const ICONS = {
  external: '<path d="M14 3h7v7"/><path d="M10 14 21 3"/><path d="M21 14v5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5"/>',
  file: '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6"/>',
  mail: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/>',
  copy: '<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  close: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  list: '<path d="M8 6h13"/><path d="M8 12h13"/><path d="M8 18h13"/><path d="M3 6h.01"/><path d="M3 12h.01"/><path d="M3 18h.01"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.9 4.9 1.4 1.4"/><path d="m17.7 17.7 1.4 1.4"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m4.9 19.1 1.4-1.4"/><path d="m17.7 6.3 1.4-1.4"/>',
  moon: '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9z"/>',
};

const state = {
  data: { jobs: [], below: [], contacts: [], runs: [], meta: {} },
  tab: "ready",
  kpi: null,
  modified: null,
  current: null,
  dirty: false,
};

/* ---------- tiny DOM helpers (text only – never innerHTML with data) ---------- */
function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") el.className = value;
    else if (key === "dataset") Object.assign(el.dataset, value);
    else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else el.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === undefined || child === null || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  svg.innerHTML = ICONS[name]; // constant markup only
  return svg;
}

function safeHref(url) {
  const text = String(url || "");
  return /^https?:\/\//i.test(text) || text.startsWith("/files/") ? text : "";
}

function linkButton(label, url, iconName, cls = "btn secondary small") {
  const href = safeHref(url);
  if (!href) return null;
  return h("a", { class: cls, href, target: "_blank", rel: "noopener noreferrer" }, icon(iconName), label);
}

function today() {
  return new Date().toLocaleDateString("en-CA");
}

function toast(message) {
  const el = document.getElementById("toast");
  el.textContent = message;
  el.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { el.hidden = true; }, 3500);
}

async function copyText(text, what) {
  try {
    await navigator.clipboard.writeText(text);
    toast(`${what} copied`);
  } catch {
    toast(`Could not copy ${what.toLowerCase()} – select it and press Ctrl+C`);
  }
}

/* ---------- pending edits (kept while Excel has the file locked) ---------- */
function getPending() {
  try { return JSON.parse(localStorage.getItem(PENDING_KEY) || "{}"); } catch { return {}; }
}
function setPending(map) {
  localStorage.setItem(PENDING_KEY, JSON.stringify(map));
  const count = Object.keys(map).length;
  const banner = document.getElementById("banner");
  banner.hidden = count === 0;
  banner.textContent = count
    ? `${count} change${count > 1 ? "s" : ""} waiting: the tracker is open in Excel. Close Excel and they will save automatically.`
    : "";
}

async function postEdit(jobId, fields) {
  const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Dashboard": "1" },
    body: JSON.stringify(fields),
  });
  const body = await res.json().catch(() => ({}));
  return { status: res.status, body };
}

async function saveEdit(jobId, fields) {
  let result;
  try {
    result = await postEdit(jobId, fields);
  } catch {
    toast("Dashboard server is not reachable – is it still running?");
    return false;
  }
  if (result.status === 200) {
    const pending = getPending();
    delete pending[jobId];
    setPending(pending);
    toast("Saved to the tracker");
    await load(true);
    return true;
  }
  if (result.status === 423) {
    const pending = getPending();
    pending[jobId] = { ...(pending[jobId] || {}), ...fields };
    setPending(pending);
    toast("Excel has the tracker open – change kept, will retry");
    return true;
  }
  toast(result.body.error || `Save failed (${result.status})`);
  return false;
}

async function retryPending() {
  const pending = getPending();
  for (const [jobId, fields] of Object.entries(pending)) {
    try {
      const result = await postEdit(jobId, fields);
      if (result.status === 200 || result.status === 400) delete pending[jobId];
    } catch { return; }
  }
  const before = Object.keys(getPending()).length;
  setPending(pending);
  if (before && !Object.keys(pending).length) { toast("Waiting changes saved"); load(true); }
}

/* ---------- data ---------- */
async function load(quiet = false) {
  try {
    const res = await fetch("/api/data", { cache: "no-store" });
    state.data = await res.json();
    state.modified = state.data.meta.modified;
    render();
    if (!quiet) toast("Tracker loaded");
  } catch {
    document.getElementById("meta-line").textContent = "Could not reach the dashboard server.";
  }
}

async function poll() {
  if (state.dirty) return;
  try {
    const meta = await (await fetch("/api/meta", { cache: "no-store" })).json();
    if (meta.modified && meta.modified !== state.modified) {
      await load(true);
      toast("Tracker updated");
    }
  } catch { /* server down; next poll retries */ }
}

function isFollowUpDue(job) {
  return job.status === "Applied" && job.follow_up_due && job.follow_up_due <= today();
}

function allJobs() {
  return state.data.jobs;
}

/* ---------- render ---------- */
function renderMeta() {
  const { meta, runs } = state.data;
  const last = runs[0] ? `Last run ${String(runs[0].run_at).replace("T", " ")}` : "No runs logged yet";
  const file = meta.workbook ? meta.workbook.split(/[\\/]/).pop() : "no workbook found";
  const copyNote = file.includes("(updated") ? " (newest copy – Excel had the main file open)" : "";
  document.getElementById("meta-line").textContent = `${last} · ${file}${copyNote}`;
}

function renderKpis() {
  const jobs = allJobs();
  const count = (fn) => jobs.filter(fn).length;
  document.getElementById("k-ready").textContent = count((j) => j.status === "Ready to review");
  document.getElementById("k-applied").textContent = count((j) => j.status === "Applied");
  document.getElementById("k-interview").textContent = count((j) => j.status === "Interview" || j.status === "Offer");
  document.getElementById("k-followup").textContent = count(isFollowUpDue);
  document.getElementById("k-total").textContent = jobs.length + state.data.below.length;
}

function fillSelect(select, values) {
  const current = select.value;
  select.replaceChildren(h("option", { value: "" }, "Any"), ...values.map((v) => h("option", { value: v }, v)));
  if (values.includes(current)) select.value = current;
}

function renderFilters() {
  const statuses = [...new Set([...state.data.meta.statuses || [], ...allJobs().map((j) => j.status)])].filter(Boolean);
  const sources = [...new Set([...allJobs(), ...state.data.below].flatMap((j) => j.sources || []))].sort();
  fillSelect(document.getElementById("status-filter"), statuses);
  fillSelect(document.getElementById("source-filter"), sources);
}

function filtered(rows) {
  const q = document.getElementById("search").value.trim().toLowerCase();
  const status = document.getElementById("status-filter").value;
  const source = document.getElementById("source-filter").value;
  const sort = document.getElementById("sort").value;
  let out = rows.filter((j) => {
    if (status && j.status !== status) return false;
    if (source && !(j.sources || []).includes(source)) return false;
    if (q && ![j.company, j.role, j.location, j.job_id, j.notes].join(" ").toLowerCase().includes(q)) return false;
    return true;
  });
  const by = {
    score: (a, b) => (Number(b.score) || 0) - (Number(a.score) || 0),
    found: (a, b) => String(b.found).localeCompare(String(a.found)),
    company: (a, b) => String(a.company).localeCompare(String(b.company)),
    followup: (a, b) => String(a.follow_up_due || "9999").localeCompare(String(b.follow_up_due || "9999")),
  }[sort];
  out = out.slice().sort(by);
  return out;
}

function scoreCell(score) {
  const n = Number(score);
  const cls = n >= 4.5 ? "score high" : n >= 4 ? "score mid" : "score";
  return h("span", { class: cls, title: "Fit score (1–5)" }, Number.isFinite(n) && score !== "" ? n.toFixed(1) : "–");
}

function statusBadge(job) {
  return h("span", { class: "badge", dataset: { status: job.status } }, job.status || "–");
}

function jobsForTab() {
  let rows = allJobs();
  if (state.tab === "ready") rows = rows.filter((j) => j.status === "Ready to review");
  if (state.kpi === "applied") rows = rows.filter((j) => j.status === "Applied");
  if (state.kpi === "interview") rows = rows.filter((j) => j.status === "Interview" || j.status === "Offer");
  if (state.kpi === "followup") rows = rows.filter(isFollowUpDue);
  return filtered(rows);
}

function renderJobs() {
  const rows = jobsForTab();
  setCount(rows.length, "job");
  if (!rows.length) return empty(state.tab === "ready" ? "Nothing waiting for review. New jobs arrive with each run." : "No jobs match these filters.");
  const body = rows.map((job) => {
    const open = () => openDrawer(job.job_id);
    return h("tr", {
      class: "clickable", tabindex: "0", "aria-label": `${job.role} at ${job.company}, open details`,
      onclick: open, onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } },
    },
      h("td", { class: "col-score" }, scoreCell(job.score)),
      h("td", {}, h("div", { class: "role" }, job.role), h("div", { class: "company" }, job.company)),
      h("td", { class: "muted" }, job.location || "–"),
      h("td", { class: "col-hide-sm" }, h("div", { class: "chips" }, (job.sources || []).map((s) => h("span", { class: "chip" }, s)))),
      h("td", {}, statusBadge(job), isFollowUpDue(job) ? h("span", { class: "badge due" }, " Follow up") : null),
      h("td", { class: "num col-hide-sm muted" }, job.found || ""),
    );
  });
  return table(["Score", "Role", "Location", "Sources", "Status", "Found"], body, "jobs-table");
}

function renderBelow() {
  const rows = filtered(state.data.below);
  setCount(rows.length, "job");
  if (!rows.length) return empty("No below-threshold jobs match these filters.");
  const body = rows.map((job) => h("tr", {},
    h("td", {}, scoreCell(job.score)),
    h("td", {}, h("div", { class: "role" }, job.role), h("div", { class: "company" }, job.company)),
    h("td", { class: "muted" }, job.location || "–"),
    h("td", { class: "clip muted" }, job.gaps || ""),
    h("td", {}, statusBadge(job)),
    h("td", {}, job.status === "Below threshold"
      ? h("button", { class: "btn secondary small", type: "button", onclick: () => saveEdit(job.job_id, { status: "Queued" }) }, "Prepare anyway")
      : null),
  ));
  return table(["Score", "Role", "Location", "Why it fell short", "Status", ""], body);
}

function renderContacts() {
  const q = document.getElementById("search").value.trim().toLowerCase();
  const rows = state.data.contacts.filter((c) => !q || [c.name, c.company, c.title, c.email].join(" ").toLowerCase().includes(q));
  setCount(rows.length, "contact");
  if (!rows.length) return empty("No contacts yet.");
  const body = rows.map((c) => h("tr", {},
    h("td", {}, h("div", { class: "role" }, c.name), h("div", { class: "company" }, c.title)),
    h("td", {}, c.company),
    h("td", {}, c.email ? h("button", { class: "btn ghost small", type: "button", "aria-label": `Copy ${c.email}`, onclick: () => copyText(c.email, "Email") }, icon("copy"), c.email) : "–"),
    h("td", { class: "num muted" }, c.job_id),
  ));
  return table(["Name", "Company", "Email", "Job"], body);
}

function renderRuns() {
  const rows = state.data.runs;
  setCount(rows.length, "run");
  if (!rows.length) return empty("No runs logged yet.");
  const body = rows.map((r) => h("tr", {},
    h("td", { class: "num" }, String(r.run_at).replace("T", " ")),
    h("td", { class: "num" }, `${r.found} / ${r.new} / ${r.qualified} / ${r.prepared}`),
    h("td", { class: "num" }, r.apollo_credits),
    h("td", { class: "clip muted" }, r.skipped || r.notes || ""),
  ));
  return table(["Run at", "Found / new / 4+ / prepared", "Apollo credits", "Skipped & notes"], body);
}

function table(headers, rows, cls = "") {
  return h("div", { class: "table-wrap" },
    h("table", { class: cls }, h("thead", {}, h("tr", {}, headers.map((t) => h("th", { scope: "col" }, t)))), h("tbody", {}, rows)));
}
function empty(text) { return h("div", { class: "empty" }, text); }
function setCount(n, noun) {
  document.getElementById("count").textContent = `${n} ${noun}${n === 1 ? "" : "s"}`;
}

function render() {
  renderMeta();
  renderKpis();
  renderFilters();
  document.querySelectorAll(".tab").forEach((t) => t.setAttribute("aria-selected", String(t.dataset.tab === state.tab)));
  const jobsTab = state.tab === "ready" || state.tab === "all" || state.tab === "below";
  document.querySelectorAll("#status-filter, #source-filter, #sort").forEach((el) => { el.closest(".field").hidden = !jobsTab; });
  const view = { ready: renderJobs, all: renderJobs, below: renderBelow, contacts: renderContacts, runs: renderRuns }[state.tab]();
  document.getElementById("view").replaceChildren(view);
}

/* ---------- drawer ---------- */
function field(label, input) {
  return h("label", { class: "field" }, h("span", { class: "field-label" }, label), input);
}

function openDrawer(jobId) {
  const job = allJobs().find((j) => j.job_id === jobId);
  if (!job) return;
  state.current = job;
  state.dirty = false;
  const pending = getPending()[jobId] || {};
  const val = (k) => (pending[k] !== undefined ? pending[k] : job[k] || "");

  const status = h("select", { name: "status" }, (state.data.meta.statuses || []).map((s) => h("option", { value: s }, s)));
  status.value = val("status") || job.status;
  const applied = h("input", { type: "date", name: "applied_date", value: val("applied_date") });
  const emailed = h("input", { type: "date", name: "emailed_date", value: val("emailed_date") });
  const linked = h("input", { type: "date", name: "linkedin_date", value: val("linkedin_date") });
  const notes = h("textarea", { name: "notes", maxlength: "2000" }, val("notes"));
  const hint = h("span", { class: "dirty-hint", "aria-live": "polite" });
  const inputs = [status, applied, emailed, linked, notes];
  const markDirty = () => { state.dirty = true; hint.textContent = "Unsaved changes"; };
  inputs.forEach((el) => el.addEventListener("input", markDirty));

  const collect = () => {
    const out = {};
    for (const el of inputs) if ((el.value || "") !== String(job[el.name] || "")) out[el.name] = el.value;
    return out;
  };
  const save = async () => {
    const fields = collect();
    if (!Object.keys(fields).length) { closeDrawer(true); return; }
    if (await saveEdit(job.job_id, fields)) closeDrawer(true);
  };
  const markApplied = () => {
    status.value = "Applied";
    if (!applied.value) applied.value = today();
    markDirty();
    save();
  };

  const note = job.linkedin_note || "";
  const form = document.getElementById("drawer-form");
  form.replaceChildren(
    h("div", { class: "d-head" },
      h("div", {}, h("h2", { id: "d-title" }, job.role), h("p", { class: "company" }, `${job.company} · ${job.location || "–"} · ${job.job_id}`)),
      h("div", { class: "actions" }, scoreCell(job.score),
        h("button", { class: "btn ghost icon-only", type: "button", "aria-label": "Close details", onclick: () => closeDrawer() }, icon("close")))),
    h("div", { class: "d-body" },
      h("section", { class: "section" }, h("h3", {}, "Why it fits"), h("p", {}, job.fit_summary || "–")),
      h("section", { class: "section" }, h("h3", {}, "Gaps"), h("p", { class: "muted" }, job.gaps || "none noted")),
      job.visa_note || job.flags ? h("section", { class: "section" }, h("h3", {}, "Visa & flags"),
        h("p", {}, [job.visa_note, job.flags].filter(Boolean).join(" · "))) : null,
      h("section", { class: "section" }, h("h3", {}, "1 · Apply"),
        h("div", { class: "actions" },
          linkButton("Open application", job.links.apply, "external", "btn small"),
          linkButton("Open CV", job.links.cv, "file"),
          linkButton("Prep page & answers", job.links.prep, "list"))),
      h("section", { class: "section" }, h("h3", {}, "2 · LinkedIn"),
        job.links.linkedin || note ? [
          h("p", {}, job.linkedin_contact || ""),
          h("div", { class: "actions" },
            linkButton("Open profile", job.links.linkedin, "user"),
            note ? h("button", { class: "btn secondary small", type: "button", onclick: () => copyText(note, "Note") }, icon("copy"), "Copy note") : null),
          note ? h("textarea", { class: "note-box", readonly: true, "aria-label": "LinkedIn note" }, note) : null,
        ] : h("p", { class: "muted" }, "No LinkedIn contact found.")),
      h("section", { class: "section" }, h("h3", {}, "3 · Email decision-makers"),
        job.emails.length
          ? h("div", { class: "actions" }, job.emails.map((e) => linkButton(e.label.replace(/^✉\s*/, "Compose to "), e.url, "mail")))
          : h("p", { class: "muted" }, "No Apollo contacts for this job.")),
      h("section", { class: "section" }, h("h3", {}, "Your progress"),
        field("Status", status),
        h("div", { class: "grid-2" }, field("Applied on", applied), field("Emailed on", emailed)),
        field("LinkedIn request sent on", linked),
        field("Notes", notes)),
    ),
    h("div", { class: "d-foot" }, hint,
      h("button", { class: "btn ghost", type: "button", onclick: () => closeDrawer(true) }, "Discard"),
      job.status !== "Applied" ? h("button", { class: "btn accent", type: "button", onclick: markApplied }, icon("check"), "Mark applied today") : null,
      h("button", { class: "btn", type: "button", onclick: save }, "Save")),
  );
  const dialog = document.getElementById("drawer");
  dialog.showModal();
  dialog.querySelector(".d-head button").focus();
}

function closeDrawer(force = false) {
  const dialog = document.getElementById("drawer");
  if (state.dirty && !force) {
    const hint = dialog.querySelector(".dirty-hint");
    if (hint) hint.textContent = "Unsaved changes – Save or Discard";
    return;
  }
  state.dirty = false;
  state.current = null;
  dialog.close();
}

/* ---------- theme ---------- */
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const btn = document.getElementById("theme-btn");
  btn.replaceChildren(icon(theme === "dark" ? "sun" : "moon"));
  btn.setAttribute("aria-label", theme === "dark" ? "Switch to light theme" : "Switch to dark theme");
}

/* ---------- wiring ---------- */
function init() {
  const saved = localStorage.getItem(THEME_KEY);
  applyTheme(saved || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"));
  document.getElementById("theme-btn").addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    localStorage.setItem(THEME_KEY, next);
    applyTheme(next);
  });
  document.getElementById("refresh-btn").addEventListener("click", () => load());
  document.querySelectorAll(".tab").forEach((tab) => tab.addEventListener("click", () => {
    state.tab = tab.dataset.tab;
    state.kpi = null;
    render();
  }));
  document.querySelectorAll(".kpi").forEach((kpi) => kpi.addEventListener("click", () => {
    const k = kpi.dataset.kpi;
    state.tab = k === "ready" ? "ready" : "all";
    state.kpi = k === "ready" || k === "all" ? null : k;
    document.getElementById("status-filter").value = "";
    render();
    document.getElementById("main").focus();
  }));
  ["search", "status-filter", "source-filter", "sort"].forEach((id) =>
    document.getElementById(id).addEventListener("input", render));
  const dialog = document.getElementById("drawer");
  dialog.addEventListener("cancel", (e) => { e.preventDefault(); closeDrawer(); });
  dialog.addEventListener("click", (e) => { if (e.target === dialog) closeDrawer(); });

  setPending(getPending());
  load(true);
  setInterval(poll, POLL_MS);
  setInterval(retryPending, RETRY_MS);
}

document.addEventListener("DOMContentLoaded", init);
