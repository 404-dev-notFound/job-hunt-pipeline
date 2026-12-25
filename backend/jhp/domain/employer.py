"""Whose page is this? How far a posting's own URL supports the company name written on it.

A company name is only text: any page can say "Acme". The URL is harder to fake, so when two pages describe the same
company, title and city, the one whose address belongs to that company wins (see dedup.find_match):

* EMPLOYER  the company's own tenant on a job system (`boards.greenhouse.io/acme`) or its own domain (`careers.acme.com`);
* JOB_SITE  a known job site or job system where the address does not name the company (LinkedIn, another tenant);
* UNKNOWN   anything else. A subdomain (`acme.evil.example`) or a longer name (`acme-careers.example`) proves nothing.

Someone who registers `acme.xyz` passes as Acme: a domain name is the strongest evidence available offline.
"""
from __future__ import annotations

import re

from jhp.domain.normalize import LEGAL_SUFFIXES, host_is
from jhp.domain.url_key import is_aggregator_url, parse_url
from jhp.security.trust import ATS_ALLOWLIST, matches_domain_list

UNKNOWN, JOB_SITE, EMPLOYER = 0, 1, 2
# Job systems that name the employer in the first path segment; the others in ATS_ALLOWLIST use a subdomain.
_TENANT_IN_PATH = ("greenhouse.io", "lever.co", "ashbyhq.com", "smartrecruiters.com", "workable.com", "jobvite.com")
_SECOND_LEVEL = frozenset({"co", "com", "org", "net", "gov", "ac", "edu"})  # careers.acme.co.uk
_NOT_ALNUM = re.compile(r"[^a-z0-9]+")


def _names_company(label: str, company_key: str) -> bool:
    """`label` is the company's name written together: all its words, or its first ones ("acme" for "acme example")."""
    words = company_key.split()
    written = _NOT_ALNUM.sub("", label.lower())
    names = {"".join(words[:n]) for n in range(1, len(words) + 1)}
    return written in names or any(written == name + suffix for name in names for suffix in LEGAL_SUFFIXES)


def _own_label(host: str) -> str:
    """The label someone registered: `acme` in careers.acme.com and www.acme.co.uk."""
    labels = host.split(".")
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL:
        return labels[-3]
    return labels[-2] if len(labels) >= 2 else ""


def page_rank(url: str, company_key: str) -> int:
    parsed = parse_url(url)
    if parsed is None:
        return UNKNOWN
    if matches_domain_list(parsed.host, ATS_ALLOWLIST):
        in_path = any(host_is(parsed.host, domain) for domain in _TENANT_IN_PATH)
        tenant = parsed.path.split("/")[1] if in_path else parsed.host.split(".")[0]
        return EMPLOYER if company_key and _names_company(tenant, company_key) else JOB_SITE
    if is_aggregator_url(url):
        return JOB_SITE
    return EMPLOYER if company_key and _names_company(_own_label(parsed.host), company_key) else UNKNOWN
