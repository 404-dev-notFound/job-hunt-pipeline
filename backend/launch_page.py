"""Per-job launch page and Gmail compose links."""

from __future__ import annotations

import os
import re
from html import escape
from pathlib import Path
from string import Template
from typing import Any
from urllib.parse import quote, urlencode, urlparse

SENDER = os.environ.get("JHP_CONTACT_EMAIL", "jane.doe@example.com")
MAX_COMPOSE_URL = 1800
TEMPLATE = Path(__file__).resolve().parent / "templates" / "launch.html"


def gmail_compose_url(to: str, subject: str, body: str | None) -> str | None:
    params = {"authuser": SENDER, "view": "cm", "fs": "1", "to": to, "su": subject}
    if body is not None:
        params["body"] = body
    url = "https://mail.google.com/mail/?" + urlencode(params, quote_via=quote)
    return url if len(url) <= MAX_COMPOSE_URL else None


def safe_http_url(url: str | None) -> str:
    """Only http(s) links from scraped data may become clickable."""
    text = (url or "").strip()
    return text if urlparse(text).scheme.lower() in ("http", "https") else ""


def _file_url(path: str) -> str:
    return Path(path).resolve().as_uri()


def _link(href: str, label: str, secondary: bool = False) -> str:
    cls = "btn secondary" if secondary else "btn"
    return f'<a class="{cls}" href="{escape(href, quote=True)}" target="_blank" rel="noopener">{escape(label)}</a>'


def _copy_box(box_id: str, text: str, label: str) -> str:
    return (f'<textarea id="{box_id}" readonly>{escape(text)}</textarea>'
            f'<button class="secondary" data-copy="{box_id}">{escape(label)}</button>')


def _apply_block(job: dict[str, Any]) -> str:
    target = safe_http_url(job.get("apply_url")) or safe_http_url(job.get("url"))
    parts = [_link(target, "Open application")] if target else ['<p class="muted">No application link.</p>']
    if job.get("cv_path"):
        parts.append(_link(_file_url(job["cv_path"]), "Open CV", secondary=True))
    if job.get("cv_flag") and job["cv_flag"] != "tailored":
        parts.append(f'<p class="muted">{escape(job["cv_flag"])}</p>')
    return "".join(parts)


def _linkedin_block(job: dict[str, Any]) -> str:
    profile = safe_http_url(job.get("linkedin_url"))
    if not profile:
        return '<p class="muted">No LinkedIn contact found for this company.</p>'
    who = escape(" – ".join(x for x in (job.get("linkedin_name"), job.get("linkedin_title")) if x))
    return (f"<p>{who}</p>" + _link(profile, "Open LinkedIn profile")
            + _copy_box("li-note", job.get("linkedin_note") or "", "Copy note"))


def _email_block(contacts: list[dict[str, Any]]) -> str:
    if not contacts:
        return '<p class="muted">No Apollo contacts for this job.</p>'
    blocks = []
    for i, c in enumerate(contacts, start=1):
        name = c.get("name") or c.get("email") or f"contact {i}"
        head = f"<p><b>{escape(name)}</b> · {escape(c.get('title') or '')} · {escape(c.get('email') or 'no email')}</p>"
        if not c.get("email"):
            blocks.append(head)
            continue
        full = gmail_compose_url(c["email"], c.get("email_subject") or "", c.get("email_body") or "")
        if full:
            blocks.append(head + _link(full, f"Compose email to {name}"))
        else:
            short = gmail_compose_url(c["email"], c.get("email_subject") or "", None) or ""
            blocks.append(head + _link(short, f"Compose email to {name}")
                          + _copy_box(f"email-{i}", c.get("email_body") or "", "Copy email"))
    return "".join(blocks)


def _answers_block(folder: str) -> str:
    path = Path(folder) / "answers.md"
    if not path.exists():
        return '<p class="muted">No form answers drafted.</p>'
    sections = re.split(r"^#{2,3}\s+", path.read_text(encoding="utf-8"), flags=re.M)
    out = []
    for i, section in enumerate(s for s in sections if s.strip()):
        title, _, body = section.partition("\n")
        out.append(f"<p><b>{escape(title.strip())}</b></p>" + _copy_box(f"ans-{i}", body.strip(), "Copy"))
    return "".join(out)


def write_launch_page(job: dict[str, Any], contacts: list[dict[str, Any]], folder: str) -> str:
    Path(folder).mkdir(parents=True, exist_ok=True)
    score = job.get("score")
    html = Template(TEMPLATE.read_text(encoding="utf-8")).substitute(
        job_id=escape(job.get("job_id", "")),
        role=escape(job.get("role", "")),
        company=escape(job.get("company", "")),
        score=escape(f"{score:.1f}" if isinstance(score, (int, float)) else "–"),
        visa_note=escape(job.get("visa_note") or ""),
        fit_summary=escape(job.get("fit_summary") or ""),
        gaps=escape(job.get("gaps") or "none noted"),
        apply_block=_apply_block(job),
        linkedin_block=_linkedin_block(job),
        email_block=_email_block(contacts),
        answers_block=_answers_block(folder),
    )
    out = Path(folder) / "launch.html"
    out.write_text(html, encoding="utf-8")
    return str(out)
