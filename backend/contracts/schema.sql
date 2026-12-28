-- Shared SQLite schema, contract A2 of the local-first build plan: the state at Alembic head.
-- Revision 0001 is the original DDL, later revisions (backend/jhp/db/migrations/versions) change it; a test asserts
-- `alembic upgrade head` == this file.
-- Rules: timestamps are UTC ISO-8601 text; JSON is text guarded by CHECK(json_valid(...));
-- "owner" implements every write to the table; other packages go through its repository port or a
-- column-level INSERT (contracts/tables.py TABLE_OWNERS, REPO_PORTS, SHARED_WRITERS, WRITE_PATHS).
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
PRAGMA busy_timeout=5000;

-- owner WP1 (others via ports.SettingsRepo)
CREATE TABLE settings(id INTEGER PRIMARY KEY CHECK(id=1), privacy_ack_version TEXT, ack_at TEXT,
  wizard TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(wizard)),
  ai TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(ai)),
  apollo TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(apollo)),
  sources_tiers TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(sources_tiers)),
  ui TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(ui)));
-- owner WP8
CREATE TABLE profile(id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL DEFAULT 1, template_id TEXT,
  headline TEXT, summary TEXT,
  target_titles TEXT CHECK(target_titles IS NULL OR json_valid(target_titles)),
  include_keywords TEXT CHECK(include_keywords IS NULL OR json_valid(include_keywords)),
  exclude_keywords TEXT CHECK(exclude_keywords IS NULL OR json_valid(exclude_keywords)),
  role_families TEXT CHECK(role_families IS NULL OR json_valid(role_families)),
  target_locations TEXT CHECK(target_locations IS NULL OR json_valid(target_locations)),
  work_modes TEXT CHECK(work_modes IS NULL OR json_valid(work_modes)), visa TEXT,
  languages TEXT CHECK(languages IS NULL OR json_valid(languages)),
  hard_filters TEXT CHECK(hard_filters IS NULL OR json_valid(hard_filters)),
  excluded_companies TEXT CHECK(excluded_companies IS NULL OR json_valid(excluded_companies)),
  min_score REAL NOT NULL DEFAULT 4.0, max_prepare_per_run INTEGER NOT NULL DEFAULT 5,
  max_score_per_run INTEGER NOT NULL DEFAULT 10,
  salary_expectation TEXT CHECK(salary_expectation IS NULL OR json_valid(salary_expectation)),
  rubric_weights TEXT CHECK(rubric_weights IS NULL OR json_valid(rubric_weights)),
  base_cv_document_id INTEGER, max_cv_pages INTEGER DEFAULT 2, cover_letters_enabled INTEGER NOT NULL DEFAULT 0);
-- owner WP9
CREATE TABLE integrations(name TEXT PRIMARY KEY, config TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(config)),
  status TEXT, last_ok_at TEXT, last_error TEXT);

-- owner WP1
CREATE TABLE secrets(name TEXT PRIMARY KEY, ciphertext BLOB NOT NULL, nonce BLOB NOT NULL, key_version INTEGER NOT NULL,
  last4 TEXT, status TEXT NOT NULL DEFAULT 'untested', last_tested_at TEXT, last_error_code TEXT, created_at TEXT NOT NULL);
-- owner WP1
CREATE TABLE jobs(job_id TEXT PRIMARY KEY /* 'J-0001' */, posting_id INTEGER REFERENCES postings(id), first_seen TEXT,
  company TEXT, company_key TEXT, domain TEXT, role TEXT, role_key TEXT, location TEXT, city_key TEXT, work_mode TEXT,
  url TEXT, apply_url TEXT, visa_note TEXT, listing_key TEXT, possible_duplicate_of TEXT, is_agency INTEGER DEFAULT 0,
  origin TEXT CHECK(origin IN ('match','url','alert','board','import','paste','extension')),
  status TEXT NOT NULL CHECK(status IN ('Needs scoring','Below threshold','Queued','Ready to review','Applied',
    'Skipped','Interview','Rejected','Offer')),
  score_5 REAL, fit_summary TEXT, gaps TEXT, cv_flag TEXT, prepared_at TEXT, applied_at TEXT, emailed_at TEXT,
  linkedin_at TEXT, follow_up_due TEXT, reviewed_at TEXT, folder TEXT, notes TEXT, updated_by TEXT, created_at TEXT NOT NULL);
-- owner WP1
CREATE TABLE job_url_keys(url_key TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(job_id), seen_at TEXT);
-- owner WP1
CREATE TABLE job_sources(job_id TEXT REFERENCES jobs(job_id), source_id INTEGER, label TEXT, url TEXT, seen_at TEXT);
-- owner WP1
CREATE TABLE status_events(id INTEGER PRIMARY KEY, job_id TEXT NOT NULL, from_status TEXT, to_status TEXT NOT NULL,
  source TEXT CHECK(source IN ('user','system','import')), note TEXT, at TEXT NOT NULL);
-- owner WP1
CREATE TABLE job_followups(job_id TEXT PRIMARY KEY REFERENCES jobs(job_id) ON DELETE CASCADE,
  contact_id INTEGER REFERENCES contacts(id) ON DELETE SET NULL, channel TEXT NOT NULL, status TEXT NOT NULL,
  due_at TEXT NOT NULL, updated_at TEXT NOT NULL, revision INTEGER NOT NULL, gmail_message_id TEXT,
  draft_body TEXT, error_code TEXT);
CREATE INDEX ix_job_followups_due ON job_followups(status, due_at);

CREATE TABLE contacts(id INTEGER PRIMARY KEY, job_id TEXT REFERENCES jobs(job_id), name TEXT, title TEXT, email TEXT,
  email_status TEXT, linkedin_url TEXT, source TEXT CHECK(source IN ('manual','apollo')), apollo_person_id TEXT,
  credit_used INTEGER DEFAULT 0, email_subject TEXT, email_body TEXT, contacted_at TEXT, created_at TEXT NOT NULL);
-- owner WP1
CREATE TABLE network_log(ts TEXT NOT NULL, component TEXT NOT NULL CHECK(component IN ('worker','scanner')),
  host TEXT NOT NULL, purpose TEXT NOT NULL CHECK(purpose IN ('job_source','ai','apollo','gmail','rss','update')),
  status TEXT, bytes INTEGER CHECK(bytes IS NULL OR bytes >= 0));
  -- host only, never paths or queries; scanner rows come from its `net` NDJSON lines and fetch/liveness `hosts`
-- owner WP1
CREATE TABLE event_log(ts TEXT, action TEXT, object_type TEXT, object_id TEXT,
  meta TEXT CHECK(meta IS NULL OR json_valid(meta)));
-- owner WP6
CREATE TABLE tasks(id INTEGER PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(payload)),
  status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','running','succeeded','failed')),
  result TEXT CHECK(result IS NULL OR json_valid(result)), error_code TEXT, created_at TEXT NOT NULL,
  finished_at TEXT);  -- api routers INSERT queued rows (SHARED_WRITERS), WP6 runs them

-- owner WP2
CREATE TABLE sources(id INTEGER PRIMARY KEY, seed_id TEXT UNIQUE, seed_version TEXT, scope TEXT CHECK(scope IN
  ('seed','template','custom')), region TEXT, name TEXT, sector TEXT, tier INTEGER, is_agency INTEGER DEFAULT 0,
  kind TEXT CHECK(kind IN ('ats_api','careers_page','rss','json_api','posting_url','alerts_rss','gmail','extension','guest_cli','helper')),
  provider TEXT, config TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(config)), evidence TEXT, scrape_status TEXT, verified_on TEXT,
  enabled INTEGER NOT NULL DEFAULT 1, user_modified INTEGER NOT NULL DEFAULT 0, retired INTEGER NOT NULL DEFAULT 0,
  last_ok_at TEXT, fail_count INTEGER NOT NULL DEFAULT 0, job_family TEXT,
  status_reason TEXT, next_retry_at TEXT);
  -- status_reason = models.SourceReason; next_retry_at = not scanned before this time (failing for a passing reason)
-- owner WP2
CREATE TABLE scan_cycles(id INTEGER PRIMARY KEY, run_id INTEGER, started_at TEXT, finished_at TEXT, sources_total INTEGER,
  sources_ok INTEGER, sources_failed TEXT CHECK(sources_failed IS NULL OR json_valid(sources_failed)), postings_new INTEGER);
-- owner WP2
CREATE TABLE scan_source_results(id INTEGER PRIMARY KEY, scan_cycle_id INTEGER NOT NULL, run_id INTEGER, source_id INTEGER NOT NULL,
  source_name TEXT NOT NULL, provider TEXT, status TEXT NOT NULL, postings_found INTEGER NOT NULL DEFAULT 0,
  postings_recent INTEGER NOT NULL DEFAULT 0, postings_new INTEGER NOT NULL DEFAULT 0, pages_read INTEGER NOT NULL DEFAULT 0,
  truncated INTEGER NOT NULL DEFAULT 0, truncation_reason TEXT, error_code TEXT,
  http_status INTEGER, duration_ms INTEGER NOT NULL DEFAULT 0, at TEXT NOT NULL, UNIQUE(scan_cycle_id, source_id));
  -- what one source returned in one scan, for the Activity page; the newest 50 scans are kept. The name is copied, so the
  -- history stays readable when a source is renamed or removed
-- owner WP3
CREATE TABLE inbox(id INTEGER PRIMARY KEY, client_id TEXT UNIQUE, origin TEXT NOT NULL, source_id INTEGER,
  payload TEXT NOT NULL CHECK(json_valid(payload)), received_at TEXT NOT NULL, processed_at TEXT,
  result TEXT CHECK(result IS NULL OR json_valid(result)));  -- every source lands here first (WP2/WP9 insert, WP3 consumes)
  -- payload = models.InboxPayload (NormalizedPosting) as JSON (models.inbox_payload_json); result = models.IngestResult
-- owner WP3
CREATE TABLE postings(id INTEGER PRIMARY KEY, source_id INTEGER, url_key TEXT UNIQUE, url TEXT, apply_url TEXT,
  company TEXT, company_key TEXT, role TEXT, role_key TEXT, location TEXT, city_key TEXT, work_mode TEXT,
  remote_scope TEXT CHECK(remote_scope IS NULL OR json_valid(remote_scope)),
  requisition_id TEXT, listing_identity TEXT, country TEXT, salary TEXT, posted_at TEXT, closes_at TEXT, first_seen_at TEXT,
  last_seen_at TEXT, closed_at TEXT, lang TEXT, description_text TEXT CHECK(length(description_text)<=12000),
  description_hash TEXT, trust_score REAL, trust_flags TEXT CHECK(trust_flags IS NULL OR json_valid(trust_flags)),
  guard_report TEXT CHECK(guard_report IS NULL OR json_valid(guard_report)), is_agency INTEGER DEFAULT 0, liveness TEXT);
-- owner WP2
CREATE TABLE posting_sightings(posting_id INTEGER, scan_cycle_id INTEGER, seen_at TEXT, url TEXT);

-- owner WP3
CREATE TABLE job_scores(id INTEGER PRIMARY KEY, job_id TEXT NOT NULL, scorer TEXT CHECK(scorer IN ('rules','triage',
  'evaluate','import_career_ops','import_ai_job_search')), fit_100 INTEGER, score_5 REAL, band TEXT, verdict TEXT,
  confidence TEXT, gates TEXT CHECK(gates IS NULL OR json_valid(gates)),
  risk_flags TEXT CHECK(risk_flags IS NULL OR json_valid(risk_flags)), legitimacy_tier TEXT, triage_5 REAL,
  weights TEXT CHECK(weights IS NULL OR json_valid(weights)), penalties INTEGER,
  rubric_version TEXT, prompt_version TEXT, profile_version INTEGER, input_hash TEXT, model TEXT, tokens_in INTEGER,
  tokens_out INTEGER, filter_fail TEXT, run_step_id INTEGER, created_at TEXT NOT NULL,
  evaluation TEXT CHECK(evaluation IS NULL OR json_valid(evaluation)));
  -- evaluation = the verified models.Evaluation JSON of an `evaluate` row; GET /api/jobs/{id}/evaluation returns the latest

-- owner WP4
CREATE TABLE ai_usage(ts TEXT, run_step_id INTEGER, provider TEXT, model TEXT, tier TEXT, tokens_in INTEGER,
  tokens_out INTEGER, tokens_cached INTEGER, est_cost_usd REAL);
-- owner WP4
CREATE TABLE llm_cache(cache_key TEXT PRIMARY KEY, response TEXT CHECK(response IS NULL OR json_valid(response)), expires_at TEXT);

-- owner WP5
CREATE TABLE fact_base(id INTEGER PRIMARY KEY, kind TEXT CHECK(kind IN ('contact','experience','education','project','skill',
  'certification','award','metric','bullet','link','language')), data TEXT NOT NULL CHECK(json_valid(data)), source_document_id INTEGER,
  source_quote TEXT, status TEXT CHECK(status IN ('unverified','confirmed','rejected')), provenance TEXT CHECK(provenance IN
  ('cv_quote','user_typed','derived_unverified','user_cannot_confirm')), confirmed_at TEXT, supersedes INTEGER, ord INTEGER);
-- owner WP5
CREATE TABLE documents(id INTEGER PRIMARY KEY, job_id TEXT, kind TEXT CHECK(kind IN ('cv_upload','base_cv_tex','tailored_tex',
  'tailored_pdf','answers_md','outreach_md','cover_md','launch_html','export_zip')), path TEXT NOT NULL, sha256 TEXT,
  size INTEGER, mime TEXT, guard_report TEXT CHECK(guard_report IS NULL OR json_valid(guard_report)), created_at TEXT NOT NULL);
-- owner WP5
CREATE TABLE cv_decisions(job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE, slot_id TEXT NOT NULL,
  decision TEXT NOT NULL CHECK(decision IN ('accepted','dismissed')), decided_at TEXT NOT NULL, PRIMARY KEY(job_id, slot_id));
  -- the user's accept/dismiss marks on a job's suggested CV changes (CvChange.slot_id); PUT /api/cv/decisions replaces a job's rows

-- owner WP6
CREATE TABLE schedule(id INTEGER PRIMARY KEY CHECK(id=1), slot_times TEXT NOT NULL DEFAULT '09:30,13:30,17:30,21:30',
  tz TEXT NOT NULL DEFAULT 'UTC', enabled INTEGER NOT NULL DEFAULT 0, paused_until TEXT, catch_up_window_h INTEGER DEFAULT 12,
  next_run_at TEXT, last_run_at TEXT);
-- owner WP6
CREATE TABLE runs(id INTEGER PRIMARY KEY, trigger TEXT CHECK(trigger IN ('schedule','manual','onboarding')), slot_utc TEXT UNIQUE,
  dry_run INTEGER DEFAULT 0, status TEXT NOT NULL, started_at TEXT, finished_at TEXT,
  counts TEXT CHECK(counts IS NULL OR json_valid(counts)), skipped TEXT CHECK(skipped IS NULL OR json_valid(skipped)),
  tokens_in INTEGER DEFAULT 0, tokens_out INTEGER DEFAULT 0, est_cost_usd REAL DEFAULT 0, apollo_credits INTEGER DEFAULT 0, notes TEXT);
-- owner WP6
CREATE TABLE run_steps(id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL, name TEXT NOT NULL, kind TEXT, job_id TEXT, status TEXT,
  attempts INTEGER DEFAULT 0, started_at TEXT, finished_at TEXT, error_code TEXT, error_detail TEXT, model TEXT,
  tokens_in INTEGER, tokens_out INTEGER, UNIQUE(run_id, name, job_id));
  -- run-level steps store job_id '' (RUN_LEVEL_JOB_ID): SQLite treats NULLs as distinct in UNIQUE

-- owner WP9
CREATE TABLE ingest_tokens(id INTEGER PRIMARY KEY, token_sha256 TEXT UNIQUE NOT NULL, label TEXT,
  scope TEXT NOT NULL DEFAULT 'ingest' CHECK(scope='ingest'), created_at TEXT NOT NULL, last_used_at TEXT, revoked_at TEXT,
  client TEXT CHECK(client IS NULL OR client IN ('extension','contrib')), expires_at TEXT);
  -- client NULL = legacy row whose client lives in the stopgap integrations row `ingest_token_meta` (WP9 removes it);
  -- the ingest gateway treats a token with no client at all as unusable
-- owner WP9
CREATE TABLE source_events(id INTEGER PRIMARY KEY, source TEXT, type TEXT, wall TEXT CHECK(wall IN ('login','captcha',
  'human_check','blocked','rate_limited','extraction_failed')), url TEXT, evidence TEXT, at TEXT NOT NULL);
