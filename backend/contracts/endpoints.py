"""The HTTP API endpoint list (contract A8), mirrored in contracts/openapi-endpoints.md.

contracts/api_stub.py turns this list into FastAPI routes that answer 501, and
contracts/openapi.json is generated from them for the typed frontend client.
Owners implement their rows in jhp/api/routers/<module>.py.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Endpoint:
    method: str
    path: str
    owner: str
    summary: str
    planned: bool = False  # contract only: not implemented yet; the owner's conformance test skips it until the flag goes


ENDPOINTS: tuple[Endpoint, ...] = (
    Endpoint("GET", "/healthz", "WP1", "Liveness probe"),
    Endpoint("POST", "/api/session", "WP1", "Log in: exchange the access token for the jhp_access cookie"),
    Endpoint("DELETE", "/api/session", "WP1", "Log out: clear the jhp_access cookie"),
    Endpoint("GET", "/api/time", "WP1", "Server time and timezone"),
    Endpoint("GET", "/api/version", "WP1", "App and contract version"),
    Endpoint("GET", "/api/settings", "WP1", "Read settings"),
    Endpoint("PUT", "/api/settings", "WP1", "Replace settings"),
    Endpoint("GET", "/api/secrets", "WP1", "List secret names, last4 and status"),
    Endpoint("PUT", "/api/secrets/{name}", "WP1", "Store a secret (write-only)"),
    Endpoint("DELETE", "/api/secrets/{name}", "WP1", "Delete a secret"),
    Endpoint("POST", "/api/export", "WP1", "Queue an export task"),
    Endpoint("POST", "/api/delete-everything", "WP1", "Queue delete-everything (typed confirmation)"),
    Endpoint("GET", "/api/network-log", "WP1", "Outbound host log"),
    Endpoint("GET", "/api/jobs", "WP1", "List jobs"),
    Endpoint("GET", "/api/jobs/{id}", "WP1", "Read a job"),
    Endpoint("PATCH", "/api/jobs/{id}", "WP1", "Update status, notes or dates"),
    Endpoint("GET", "/api/jobs/{id}/events", "WP1", "Status history of a job"),
    Endpoint("GET", "/api/jobs/{id}/documents", "WP1", "Documents of a job"),
    Endpoint("GET", "/api/documents/{id}/download", "WP1", "Download a document as an attachment"),
    Endpoint("GET", "/api/jobs/{id}/contacts", "WP1", "Contacts of a job", planned=True),
    Endpoint("GET", "/api/jobs/{id}/activity", "WP1", "Timestamped application activity"),
    Endpoint("GET", "/api/jobs/{id}/follow-up", "WP1", "Read a job follow-up"),
    Endpoint("PUT", "/api/jobs/{id}/follow-up", "WP1", "Schedule a job follow-up"),
    Endpoint("PATCH", "/api/jobs/{id}/follow-up", "WP1", "Record a follow-up outcome"),
    Endpoint("POST", "/api/jobs/{id}/contacts", "WP1", "Add a contact"),
    Endpoint("DELETE", "/api/contacts/{id}", "WP1", "Delete a contact"),
    Endpoint("GET", "/api/jobs/{id}/scores", "WP3", "Score history of a job"),
    Endpoint("GET", "/api/jobs/{id}/evaluation", "WP3", "Latest stored evaluation of a job"),
    Endpoint("GET", "/api/profile", "WP8", "Read the profile"),
    Endpoint("PUT", "/api/profile", "WP8", "Replace the profile"),
    Endpoint("GET", "/api/templates", "WP8", "Job-type templates"),
    Endpoint("GET", "/api/wizard", "WP8", "Wizard state"),
    Endpoint("PUT", "/api/wizard", "WP8", "Save wizard state"),
    Endpoint("POST", "/api/wizard/test-ai", "WP8", "Queue an AI key test task"),
    Endpoint("POST", "/api/wizard/test-apollo", "WP8", "Queue an Apollo key test task"),
    Endpoint("POST", "/api/cv/upload", "WP5", "Upload a CV (multipart, at most 5 MB)"),
    Endpoint("GET", "/api/facts", "WP5", "List fact cards"),
    Endpoint("PATCH", "/api/facts/{id}", "WP5", "Edit or confirm a fact card"),
    Endpoint("POST", "/api/facts/confirm-all", "WP5", "Confirm all verified fact cards"),
    Endpoint("GET", "/api/cv/base", "WP5", "Base CV metadata"),
    Endpoint("GET", "/api/jobs/{id}/cv/diff", "WP5", "Base vs tailored CV diff"),
    Endpoint("GET", "/api/jobs/{id}/guard-report", "WP5", "CV guard report"),
    Endpoint("POST", "/api/jobs/{id}/reviewed", "WP5", "Mark the launch pack reviewed"),
    Endpoint("GET", "/api/cv/decisions", "WP5", "Read the accept/dismiss decisions of one job's CV changes", planned=True),
    Endpoint("PUT", "/api/cv/decisions", "WP5", "Replace the accept/dismiss decisions of one job's CV changes", planned=True),
    Endpoint("GET", "/api/schedule", "WP6", "Read the schedule"),
    Endpoint("PUT", "/api/schedule", "WP6", "Replace the schedule"),
    Endpoint("POST", "/api/runs", "WP6", "Run now or dry run"),
    Endpoint("GET", "/api/runs", "WP6", "List runs"),
    Endpoint("GET", "/api/runs/{id}", "WP6", "Read a run with its stages and sources"),
    Endpoint("GET", "/api/runs/{id}/network", "WP6", "Outside connections of a run, per host"),
    Endpoint("GET", "/api/events", "WP6", "Server-sent events"),
    Endpoint("GET", "/api/tasks/{id}", "WP6", "Read a task"),
    Endpoint("GET", "/api/usage", "WP4", "Estimated AI spend today and this month"),
    Endpoint("GET", "/api/sources/job-boards", "WP2", "Job board directory and public scanner presets"),
    Endpoint("GET", "/api/sources", "WP2", "List sources"),
    Endpoint("PATCH", "/api/sources", "WP2", "Bulk enable or disable sources"),
    Endpoint("POST", "/api/sources/custom", "WP2", "Add a custom source"),
    Endpoint("POST", "/api/sources/add-url", "WP2", "Add a source from a careers URL"),
    Endpoint("GET", "/api/sources/health", "WP2", "Source health"),
    Endpoint("GET", "/api/integrations/{name}", "WP9", "Read an integration (alerts, gmail, apollo, tiers)"),
    Endpoint("PUT", "/api/integrations/{name}", "WP9", "Configure an integration (alerts, gmail, apollo, tiers)"),
    Endpoint("GET", "/api/oauth/gmail/start", "WP9", "Start the Gmail OAuth flow"),
    Endpoint("GET", "/api/oauth/gmail/callback", "WP9", "Gmail OAuth loopback callback"),
    Endpoint("POST", "/api/import/eml", "WP9", "Import alert emails (.eml)"),
    Endpoint("POST", "/api/import/csv", "WP9", "Import postings from CSV"),
    Endpoint("POST", "/api/paste", "WP9", "Paste a posting or URL"),
    Endpoint("POST", "/api/ingest-tokens", "WP9", "Issue an ingest token (shown once)"),
    Endpoint("GET", "/api/ingest-tokens", "WP9", "List ingest tokens"),
    Endpoint("DELETE", "/api/ingest-tokens/{id}", "WP9", "Revoke an ingest token"),
    Endpoint("POST", "/api/ingest/v1/postings", "WP9", "Click-to-save / contrib posting ingest"),
    Endpoint("POST", "/api/ingest/v1/events", "WP9", "Wall event from the extension or contrib tools"),
    Endpoint("GET", "/api/ingest/v1/status", "WP9", "Token client and tier states (contrib CLI preflight)", planned=True),
    Endpoint("POST", "/api/apollo/search", "WP9", "Find contacts at a job's company (no credit used)", planned=True),
    Endpoint("POST", "/api/apollo/reveal", "WP9", "Reveal one contact's email (spends an Apollo credit)", planned=True),
)

PLANNED_MARK = " [planned]"
_ROW = re.compile(r"^(GET|PUT|POST|PATCH|DELETE) +(\S+) +(WP\d+) +(.+)$")


def parse_markdown(text: str) -> list[Endpoint]:
    """Read the ```endpoints fenced block of openapi-endpoints.md: `METHOD PATH OWNER summary` per line."""
    rows: list[Endpoint] = []
    inside = False
    for line in text.splitlines():
        if line.strip() == "```endpoints":
            inside = True
            continue
        if inside and line.strip() == "```":
            break
        if inside and line.strip():
            match = _ROW.match(line.strip())
            if not match:
                raise ValueError(f"malformed endpoint row: {line!r}")
            method, path, owner, summary = match.groups()
            planned = summary.endswith(PLANNED_MARK)
            rows.append(Endpoint(method, path, owner, summary.removesuffix(PLANNED_MARK), planned))
    return rows


def render_markdown_block() -> str:
    width = max(len(e.path) for e in ENDPOINTS)
    lines = [f"{e.method:<6} {e.path:<{width}} {e.owner:<4} {e.summary}{PLANNED_MARK if e.planned else ''}" for e in ENDPOINTS]
    return "```endpoints\n" + "\n".join(lines) + "\n```"
