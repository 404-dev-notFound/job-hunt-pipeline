"""Parse job-alert e-mails into postings with templates that are data (config/alert_templates.json).

Only what the mail itself shows is used: the job link (reduced to a canonical URL built from the job id, so
tracking parameters and redirect wrappers never reach the database), the link text as the title, and the text
that follows the link as company and location. The posting body is NOT in an alert; the user or the T0/T2
tiers fetch it. Links on other hosts, hidden elements and senders outside the template's domains are ignored.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from contracts.models import PostingOrigin
from jhp.integrations.alerts_rss import _title_and_company
from jhp.integrations.eml import ParsedEmail
from jhp.integrations.postings import PostingError, build_posting
from jhp.integrations.textutil import is_hidden_element
from jhp.integrations.urls import clean_https_url, unwrap_google_redirect

CONFIG_PATH = Path(__file__).with_name("config") / "alert_templates.json"
UNKNOWN_COMPANY = "Unknown company"
_FIELDS = ("company", "location", "salary")
_INLINE = frozenset({"b", "i", "u", "strong", "em", "font", "small", "big", "sub", "sup"})
_VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"})
_MAX_FOLLOWERS = 4
_MAX_TOKEN_CHARS = 200
_TEXT_URL = re.compile(r"https://[^\s<>\"']{1,2048}")


@dataclass(frozen=True)
class AlertTemplate:
    id: str
    source_label: str
    sender_domains: tuple[str, ...]
    link_host_suffixes: tuple[str, ...]
    link_pattern: re.Pattern[str]
    canonical_url: str
    fields: tuple[str, ...]
    split: str | None

    def accepts_sender(self, sender: str) -> bool:
        domain = sender.rpartition("@")[2]
        return bool(domain) and any(domain == d or domain.endswith("." + d) for d in self.sender_domains)

    def accepts_host(self, host: str) -> bool:
        return any(host == s or host.endswith("." + s) for s in self.link_host_suffixes)


def _template(raw: dict[str, Any]) -> AlertTemplate:
    try:
        pattern = re.compile(raw["link_pattern"])
        canonical = raw["canonical_url"]
        fields = tuple(raw.get("fields", []))
        if pattern.groups != 1:
            raise ValueError("link_pattern needs exactly one capture group (the job id)")
        if not canonical.startswith("https://") or set(re.findall(r"\{(\w+)\}", canonical)) - {"id", "host"}:
            raise ValueError("canonical_url must be https and use only {id} and {host}")
        if any(f not in _FIELDS for f in fields):
            raise ValueError("unknown field name")
        return AlertTemplate(
            id=str(raw["id"]), source_label=str(raw["source_label"]),
            sender_domains=tuple(d.lower() for d in raw["sender_domains"]),
            link_host_suffixes=tuple(d.lower() for d in raw["link_host_suffixes"]),
            link_pattern=pattern, canonical_url=canonical, fields=fields, split=raw.get("split"),
        )
    except (KeyError, TypeError, re.error) as error:
        raise ValueError(f"invalid alert template: {error}") from error


@dataclass(frozen=True)
class AlertTemplates:
    templates: tuple[AlertTemplate, ...]
    max_postings_per_mail: int

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> AlertTemplates:
        return cls(tuple(_template(t) for t in raw["templates"]), int(raw.get("max_postings_per_mail", 50)))

    @classmethod
    def load_default(cls) -> AlertTemplates:
        return cls.from_dict(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))


Token = tuple[Literal["link", "text"], str, str]  # ("link", href, text) or ("text", "", text)


class _Tokenizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tokens: list[Token] = []
        self._skip: list[str] = []
        self._buf: list[str] = []
        self._href: str | None = None
        self._anchor: list[str] = []

    def _flush(self) -> None:
        text = " ".join("".join(self._buf).split())
        self._buf = []
        if text:
            self.tokens.append(("text", "", text))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _VOID:
            if not self._skip:
                self._flush()
            return
        if self._skip or is_hidden_element(tag, attrs):
            self._skip.append(tag)
            return
        if tag == "a":
            self._flush()
            self._href = dict(attrs).get("href") or ""
            self._anchor = []
        elif tag not in _INLINE:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID:
            return
        if self._skip:
            if tag in self._skip:
                while self._skip and self._skip.pop() != tag:
                    pass
            return
        if tag == "a" and self._href is not None:
            self.tokens.append(("link", self._href, " ".join("".join(self._anchor).split())))
            self._href, self._anchor = None, []
        elif tag not in _INLINE:
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        (self._anchor if self._href is not None else self._buf).append(data)


def _html_tokens(html: str) -> list[Token]:
    parser = _Tokenizer()
    try:
        parser.feed(html)
        parser.close()
    except (AssertionError, ValueError, RecursionError):
        pass
    parser._flush()
    return parser.tokens


def _text_tokens(text: str) -> list[Token]:
    """Plain-text alerts: a URL on its own line is a link whose text is the previous non-URL line."""
    tokens: list[Token] = []
    previous = ""
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        match = _TEXT_URL.fullmatch(line)
        if match:
            if previous and tokens and tokens[-1][2] == previous:
                tokens.pop()  # the title line belongs to this link, not to the previous job's fields
            tokens.append(("link", line, previous))
            previous = ""
        else:
            tokens.append(("text", "", line))
            previous = line
    return tokens


def _job_id(template: AlertTemplate, href: str) -> tuple[str, str] | None:
    url = clean_https_url(href)
    if url is None:
        return None
    parts = urlsplit(url)
    if not template.accepts_host(parts.hostname or ""):
        return None
    match = template.link_pattern.search(parts.path + ("?" + parts.query if parts.query else ""))
    return (match.group(1), parts.hostname or "") if match else None


def _fields(template: AlertTemplate, followers: list[str]) -> dict[str, str]:
    values = [t[:_MAX_TOKEN_CHARS] for t in followers[:_MAX_FOLLOWERS]]
    if template.split and values:
        values = [part.strip() for part in values[0].split(template.split)]
    return {name: values[i] for i, name in enumerate(template.fields) if i < len(values) and values[i]}


GOOGLE_ALERTS = "googlealerts-noreply@google.com"


def supports_sender(sender: str, templates: AlertTemplates | None = None) -> bool:
    return sender == GOOGLE_ALERTS or any(t.accepts_sender(sender) for t in (templates or AlertTemplates.load_default()).templates)


def _google_jobs(mail: ParsedEmail, origin: PostingOrigin, templates: AlertTemplates) -> list:
    """Decode a known Google wrapper locally. Only emit canonical links matched by a supported board."""
    tokens = _html_tokens(mail.html_raw) if mail.html_raw.strip() else _text_tokens(mail.text)
    postings = []
    seen: set[str] = set()
    for kind, href, text in tokens:
        if kind != "link" or not text or not (target := unwrap_google_redirect(href)):
            continue
        for template in templates.templates:
            match = _job_id(template, target)
            if not match:
                continue
            url = template.canonical_url.format(id=match[0], host=match[1])
            if url in seen:
                break
            title, company = _title_and_company(text, url)
            try:
                postings.append(build_posting(origin=origin, source_label="Google Alerts", title=title, company=company, url=url))
            except PostingError:
                break
            seen.add(url)
            if len(postings) >= templates.max_postings_per_mail:
                return postings
            break
    return postings


def parse_alert_mail(mail: ParsedEmail, origin: PostingOrigin, templates: AlertTemplates | None = None) -> list:
    """Postings found in one parsed alert mail ([] when no template applies to the sender)."""
    templates = templates or AlertTemplates.load_default()
    if mail.sender == GOOGLE_ALERTS:
        return _google_jobs(mail, origin, templates)
    template = next((t for t in templates.templates if t.accepts_sender(mail.sender)), None)
    if template is None:
        return []
    tokens = _html_tokens(mail.html_raw) if mail.html_raw.strip() else _text_tokens(mail.text)
    job_marks: list[tuple[int, str, str, str]] = []  # (token index, job id, host, title)
    for index, (kind, href, text) in enumerate(tokens):
        if kind == "link" and text:
            found = _job_id(template, href)
            if found:
                job_marks.append((index, found[0], found[1], text))
    seen: set[str] = set()
    postings = []
    for position, (index, job_id, host, title) in enumerate(job_marks):
        if job_id in seen:
            continue
        seen.add(job_id)
        end = job_marks[position + 1][0] if position + 1 < len(job_marks) else len(tokens)
        followers = [t[2] for t in tokens[index + 1:end] if t[2]]
        fields = _fields(template, followers)
        location = fields.get("location")
        try:
            postings.append(build_posting(
                origin=origin, source_label=template.source_label, title=title,
                company=fields.get("company") or UNKNOWN_COMPANY,
                url=template.canonical_url.format(id=job_id, host=host), location=location,
                salary_text=fields.get("salary"),
                workplace="remote" if location and location.lower().startswith("remote") else None,
            ))
        except PostingError:
            continue
        if len(postings) >= templates.max_postings_per_mail:
            break
    return postings
