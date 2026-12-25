"""Launch pack: one self-contained HTML page per prepared job (port of backend/launch_page.py).

Prepare-only: the page opens the application link and offers Gmail compose links and copy boxes, and the user
does the final click. It contains no form, no network call and no auto-submit. Every dynamic value is HTML-escaped,
only https links are clickable, and a Content-Security-Policy meta pins the one static inline script by hash.
"""
from __future__ import annotations

import base64
import hashlib
import re
from html import escape
from pathlib import Path
from string import Template
from urllib.parse import quote, urlencode, urlparse

from jhp.drafts.document import without_checks
from jhp.pipeline.ports import ContactView, JobView

MAX_COMPOSE_URL = 1800
TEMPLATE = Path(__file__).resolve().parent / "templates" / "launch.html"
_EMAIL = re.compile(r"^[^@\s<>]{1,64}@[A-Za-z0-9.-]{1,189}\.[A-Za-z]{2,24}$")
MAX_ANSWER_SECTIONS = 40

SCRIPT = (
    "document.querySelectorAll('button[data-copy]').forEach(function (b) {"
    "b.addEventListener('click', function () {"
    "var src = document.getElementById(b.getAttribute('data-copy'));"
    "navigator.clipboard.writeText(src.value).then(function () {"
    "var old = b.textContent; b.textContent = 'Copied'; setTimeout(function () { b.textContent = old; }, 1500);"
    "});});});"
)


def script_hash() -> str:
    return base64.b64encode(hashlib.sha256(SCRIPT.encode("utf-8")).digest()).decode("ascii")


def safe_https_url(url: str | None) -> str:
    """Only https links from scraped data may become clickable."""
    text = (url or "").strip()
    parsed = urlparse(text)
    return text if parsed.scheme.lower() == "https" and parsed.netloc else ""


def gmail_compose_url(to: str, subject: str, body: str | None) -> str | None:
    if not _EMAIL.match(to):
        return None
    params = {"view": "cm", "fs": "1", "to": to, "su": subject}
    if body is not None:
        params["body"] = body
    url = "https://mail.google.com/mail/?" + urlencode(params, quote_via=quote)
    return url if len(url) <= MAX_COMPOSE_URL else None


def _link(href: str, label: str, secondary: bool = False) -> str:
    css = "btn secondary" if secondary else "btn"
    return f'<a class="{css}" href="{escape(href, quote=True)}" target="_blank" rel="noopener noreferrer">{escape(label)}</a>'


def _copy_box(box_id: str, text: str, label: str) -> str:
    return (f'<textarea id="{box_id}" readonly>{escape(text)}</textarea>'
            f'<button class="secondary" data-copy="{box_id}">{escape(label)}</button>')


def _apply_block(job: JobView, cv_href: str | None) -> str:
    target = safe_https_url(job.apply_url) or safe_https_url(job.url)
    parts = [_link(target, "Open application")] if target else ['<p class="muted">No application link.</p>']
    if cv_href and not urlparse(cv_href).scheme and ".." not in cv_href.split("/"):
        parts.append(_link(cv_href, "Open CV", secondary=True))
    if job.cv_flag and job.cv_flag != "tailored":
        parts.append(f'<p class="muted">{escape(job.cv_flag)}</p>')
    return "".join(parts)


def _contact_block(index: int, c: ContactView) -> str:
    name = c.name or c.email or f"contact {index}"
    head = f"<p><b>{escape(name)}</b> {escape(c.title or '')} {escape(c.email or 'no email')}</p>"
    parts = [head]
    profile = safe_https_url(c.linkedin_url)
    if profile:
        parts.append(_link(profile, "Open LinkedIn profile", secondary=True))
    if c.email and _EMAIL.match(c.email):
        subject, body = c.email_subject or "", c.email_body or ""
        full = gmail_compose_url(c.email, subject, body)
        if full:
            parts.append(_link(full, f"Compose email to {name}"))
        else:
            short = gmail_compose_url(c.email, subject, None)
            if short:
                parts.append(_link(short, f"Compose email to {name}"))
            parts.append(_copy_box(f"email-{index}", body, "Copy email"))
    return "".join(parts)


def _contacts_block(contacts: list[ContactView]) -> str:
    if not contacts:
        return '<p class="muted">No contacts for this job.</p>'
    return "".join(_contact_block(i, c) for i, c in enumerate(contacts, start=1))


def _answers_block(answers_md: str | None) -> str:
    if not answers_md or not answers_md.strip():
        return '<p class="muted">No form answers drafted.</p>'
    sections = re.split(r"^#{2,3}\s+", without_checks(answers_md), flags=re.M)
    out = []
    for i, section in enumerate((s for s in sections if s.strip()), start=0):
        if i >= MAX_ANSWER_SECTIONS:
            break
        title, _, body = section.partition("\n")
        out.append(f"<p><b>{escape(title.strip())}</b></p>" + _copy_box(f"ans-{i}", body.strip(), "Copy"))
    return "".join(out) or '<p class="muted">No form answers drafted.</p>'


def build_launch_html(job: JobView, contacts: list[ContactView], answers_md: str | None, cv_href: str | None) -> str:
    score = f"{job.score_5:.1f}" if isinstance(job.score_5, (int, float)) else "-"
    return Template(TEMPLATE.read_text(encoding="utf-8")).substitute(
        script_hash=script_hash(), script=SCRIPT, job_id=escape(job.job_id), role=escape(job.role),
        company=escape(job.company), score=escape(score), visa_note=escape(job.visa_note or ""),
        fit_summary=escape(job.fit_summary or ""), gaps=escape(job.gaps or "none noted"),
        apply_block=_apply_block(job, cv_href), contacts_block=_contacts_block(contacts),
        answers_block=_answers_block(answers_md),
    )
