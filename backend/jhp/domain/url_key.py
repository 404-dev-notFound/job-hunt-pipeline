"""Canonical posting-URL keys for deterministic dedup, one key per posting however it is linked.

Derived from the upstream scanner project (c) Santiago Fernandez de Valderrama, MIT (url-key.mjs and lib/linkedin-url.mjs at
f71ce045). Python port of normalizeUrl, canonicalJobKey, the aggregator rules and the language-parameter key.
A 200-URL golden file generated from the Node original (tests/domain/fixtures/url_key_golden.json) pins both
implementations to the same output.

UNDER-STRIP ON PURPOSE: over-normalising merges two different postings silently (data loss); under-normalising
leaves a visible duplicate. Only literal tracking parameters are dropped; generic names such as ref/source/src
are kept in normalize_url (canonical_job_key drops them, for the boards where they never identify a posting).
"""
from __future__ import annotations

import re
from urllib.parse import quote, unquote, urlsplit

TRACKING_PARAMS = tuple(
    re.compile(p, re.I)
    for p in (
        r"^utm_", r"^gh_src$", r"^fbclid$", r"^gclid$", r"^mc_cid$", r"^mc_eid$", r"^igshid$", r"^_hsenc$",
        r"^_hsmi$", r"^trk$", r"^trackingid$",
    )
)
SAME_JOB_TRACKING = tuple(re.compile(p, re.I) for p in (r"^ref$", r"^src$", r"^source$", r"^lever-origin$",
                                                         r"^lever-source$", r"^rltr$"))
LANGUAGE_PARAMS = ("language", "lang", "locale")

# Multi-employer boards that re-list requisitions hosted elsewhere (upstream AGGREGATOR_SUPPLEMENT plus its
# shared scraper list). Registrable domains; matched on a label boundary, never as a substring.
AGGREGATOR_DOMAINS = frozenset({
    "indeed.com", "linkedin.com", "glassdoor.com", "ziprecruiter.com", "dice.com", "wellfound.com", "remoteok.com",
    "jobicy.com", "remotive.com", "workingnomads.com", "himalayas.app", "weworkremotely.com", "nodesk.co",
    "themuse.com", "echojobs.io", "recruit.net", "builtin.com", "zippia.com", "expertini.com", "jooble.org",
    "adzuna.com", "neuvoo.com", "talent.com", "jobisjob.com", "jobrapido.com", "careerjet.com", "trovit.com",
    "simplyhired.com", "jobtome.com", "lensa.com", "jora.com", "jobg8.com", "geebo.com", "careerbuilder.com",
    "monster.com",
})

GREENHOUSE_BOARD_HOSTS = frozenset({
    "boards.greenhouse.io", "boards.eu.greenhouse.io", "job-boards.greenhouse.io", "job-boards.eu.greenhouse.io",
    "boards-api.greenhouse.io",
})
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_SR_ID = rf"({_UUID}|\d+)"
_SR_PAGE = re.compile(rf"^/([^/]+)/{_SR_ID}(?:-[^/]*)?/?$", re.I)
_SR_API = re.compile(rf"^/v1/companies/([^/]+)/postings/{_SR_ID}/?$", re.I)
_ASHBY_APPLICATION = re.compile(rf"^(/[^/]+/{_UUID})/application/*$", re.I)
_LEVER_APPLY = re.compile(rf"^(/[^/]+/{_UUID})/apply$")
_WORKABLE = re.compile(r"^/(?:[^/]+/)?j/([a-z0-9_-]+)(?:/apply)?$")
_LINKEDIN_PATH = re.compile(r"^/(?:jobs/view/(?:.*-)?|comm/jobs/view/)(\d+)/?$")
_LINKEDIN_HOST = re.compile(r"(^|\.)linkedin\.com$")
_INDEED_HOST = re.compile(r"(^|\.)indeed\.com$")
_ID_PARAM = re.compile(r"^[\w-]+$")
_FRAGMENT_JOB = re.compile(r"^/jobs?/([^/?#]+)(?:\?[^#]*)?$", re.I)
_MAX_URL_CHARS = 8192

# WHATWG percent-encode sets: path and the application/x-www-form-urlencoded serializer.
_PATH_SAFE = "!$&'()*+,-./:;=@[]^_|~%" + "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
_FORM_SAFE = "*-._"


class _Url:
    """A parsed absolute http(s) URL, serialised the way WHATWG URL does for the parts that matter here."""

    def __init__(self, scheme: str, userinfo: str, host: str, port: str, path: str, query: list[tuple[str, str]],
                 fragment: str) -> None:
        self.scheme, self.userinfo, self.host, self.port = scheme, userinfo, host, port
        self.path, self.query, self.fragment = path, query, fragment

    def serialize(self, with_fragment: bool = False) -> str:
        auth = f"{self.userinfo}@" if self.userinfo else ""
        port = f":{self.port}" if self.port else ""
        query = "&".join(f"{_form_encode(k)}={_form_encode(v)}" for k, v in self.query)
        frag = f"#{self.fragment}" if with_fragment and self.fragment else ""
        return f"{self.scheme}://{auth}{self.host}{port}{self.path}" + (f"?{query}" if query else "") + frag


def _form_encode(text: str) -> str:
    return quote(text, safe=_FORM_SAFE, encoding="utf-8", errors="replace").replace("%20", "+")


def _parse_query(raw: str) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for part in raw.split("&"):
        if not part:
            continue
        name, _, value = part.partition("=")
        pairs.append((unquote(name.replace("+", " ")), unquote(value.replace("+", " "))))
    return pairs


def _fold_host(host: str) -> str:
    host = host.lower()
    return host[:-1] if len(host) > 1 and host.endswith(".") and not host.endswith("..") else host


def _normalize_path(path: str) -> str:
    """Resolve dot segments like WHATWG (empty segments are kept) and percent-encode the path."""
    if not path:
        return "/"
    out: list[str] = []
    segments = path.split("/")[1:]
    for i, seg in enumerate(segments):
        last = i == len(segments) - 1
        lowered = seg.lower()
        if lowered in (".", "%2e"):
            if last:
                out.append("")
        elif lowered in ("..", ".%2e", "%2e.", "%2e%2e"):
            if out:
                out.pop()
            if last:
                out.append("")
        else:
            out.append(seg)
    return quote("/" + "/".join(out), safe=_PATH_SAFE, encoding="utf-8", errors="replace")


def parse_url(raw: str) -> _Url | None:
    """Parse an absolute http(s) URL, or None (placeholder, non-http scheme, unparsable)."""
    if not isinstance(raw, str) or len(raw) > _MAX_URL_CHARS:
        return None
    text = re.sub(r"^(https?:)/{2,}", r"\1//", raw.strip(), flags=re.I)
    if not re.match(r"^https?://", text, re.I):
        return None
    try:
        parts = urlsplit(text)
        hostname = parts.hostname
        port = parts.port
    except ValueError:
        return None
    if not hostname:
        return None
    try:
        host = f"[{hostname.lower()}]" if ":" in hostname else _fold_host(hostname.encode("idna").decode("ascii"))
    except UnicodeError:
        return None
    scheme = parts.scheme.lower()
    userinfo = ""  # credentials in a URL never become part of a key or a stored source
    default = "443" if scheme == "https" else "80"
    return _Url(scheme, userinfo, host, "" if port is None or str(port) == default else str(port),
                _normalize_path(parts.path), _parse_query(parts.query), parts.fragment)


def _promote_fragment_identity(url: _Url) -> None:
    match = _FRAGMENT_JOB.match(url.fragment) if url.fragment else None
    if not match:
        return
    job_id = unquote(match.group(1))
    if not job_id:
        return
    name = "mokahr_job_id" if url.host == "app.mokahr.com" else "_fragment_job_id"
    url.query.append((name, job_id))


def normalize_url(raw: str) -> str:
    """Stable key for one posting URL; '' when the input is not a usable http(s) URL."""
    url = parse_url(raw)
    if url is None:
        return ""
    url.scheme = "https"
    _promote_fragment_identity(url)
    kept = sorted((k, v) for k, v in url.query if not any(p.search(k) for p in TRACKING_PARAMS))
    url.query = kept
    if len(url.path) > 1 and url.path.endswith("/"):
        url.path = url.path[:-1]
    return url.serialize()


def _first(url: _Url, name: str) -> str | None:
    return next((v for k, v in url.query if k == name), None)


def linkedin_path_job_id(url: _Url) -> str | None:
    match = _LINKEDIN_PATH.match(url.path)
    if match:
        return match.group(1)
    current = _first(url, "currentJobId")
    return current if current and current.isascii() and current.isdigit() else None


def _linkedin_key(url: _Url) -> str:
    if not _LINKEDIN_HOST.search(url.host):
        return ""
    job_id = linkedin_path_job_id(url)
    return f"linkedin.com:{job_id}" if job_id else ""


def _indeed_id(url: _Url) -> str | None:
    if not _INDEED_HOST.search(url.host):
        return None
    jk = _first(url, "jk")
    if jk is None:
        jk = _first(url, "vjk")
    return jk if jk and _ID_PARAM.match(jk) else None


def _greenhouse_id(url: _Url) -> str | None:
    """Greenhouse's numeric posting id. On a Greenhouse board host the id is global (`<id>`); a `gh_jid` anywhere else
    is only a claim made by that site, so it is scoped to the host (`<host>:<id>`) and a hostile page cannot take
    over the global key of a real posting. Same format as the scanner's url-key.mjs (shared fixtures)."""
    on_board_host = url.host in GREENHOUSE_BOARD_HOSTS
    path_id = None
    if on_board_host:
        match = re.search(r"/jobs/(\d+)/?$", url.path)
        token = _first(url, "token") if re.match(r"^/embed/job_app/?$", url.path) else None
        if match:
            path_id = match.group(1)
        elif token and token.isascii() and token.isdigit():
            path_id = token
    query = _first(url, "gh_jid")
    query_id = query if query and query.isascii() and query.isdigit() else None
    if path_id and query_id and path_id != query_id:
        return None
    job_id = path_id or query_id
    if not job_id:
        return None
    return job_id if on_board_host else f"{url.host}:{job_id}"


def _smartrecruiters_id(url: _Url) -> str | None:
    match = None
    if url.host == "jobs.smartrecruiters.com":
        match = _SR_PAGE.match(url.path)
    elif url.host == "api.smartrecruiters.com":
        match = _SR_API.match(url.path)
    return f"{match.group(1).lower()}/{match.group(2).lower()}" if match else None


def canonical_job_key(raw: str) -> str:
    """One key for the same job however it is linked (boards that re-list a requisition share the id)."""
    if not isinstance(raw, str) or not raw.strip():
        return ""
    url = parse_url(raw)
    if url is None:
        return ""
    linked = _linkedin_key(url)
    if linked:
        return linked
    indeed = _indeed_id(url)
    if indeed:
        return f"indeed.com:{indeed}"
    greenhouse = _greenhouse_id(url)
    if greenhouse:
        return f"greenhouse:{greenhouse}"
    sr = _smartrecruiters_id(url)
    if sr:
        return f"smartrecruiters:{sr}"
    if url.host == "jobs.ashbyhq.com":
        url.path = _ASHBY_APPLICATION.sub(r"\1", url.path)
    url.query = [
        (k, v) for k, v in url.query
        if k.lower() not in LANGUAGE_PARAMS and not any(p.search(k) for p in SAME_JOB_TRACKING)
    ]
    normalized = normalize_url(url.serialize(with_fragment=True))
    out = parse_url(normalized)
    if out is None:
        return ""
    if len(out.path) > 1:
        out.path = out.path.lower().rstrip("/") or "/"
    if re.match(r"^jobs\.(?:eu\.)?lever\.co$", out.host):
        out.path = _LEVER_APPLY.sub(r"\1", out.path)
    if out.host == "apply.workable.com":
        out.path = _WORKABLE.sub(r"/j/\1", out.path)
    return out.serialize()


posting_key = canonical_job_key


def _aggregator_domain(host: str) -> str | None:
    host = _fold_host(host)
    for domain in sorted(AGGREGATOR_DOMAINS):
        if host == domain or host.endswith("." + domain):
            return domain
    return None


def is_aggregator_url(raw: str) -> bool:
    url = parse_url(raw)
    return url is not None and _aggregator_domain(url.host) is not None


_HIMALAYAS_PATH = re.compile(r"^/companies/([a-z0-9][a-z0-9-]{0,255})/jobs/([a-z0-9][a-z0-9-]{0,255})/?$")
_UTM_ONLY = re.compile(r"^utm_[a-z_]+$")


def _himalayas_id(url: _Url) -> str | None:
    if url.host != "himalayas.app" or url.port or url.userinfo or url.scheme != "https":
        return None
    match = _HIMALAYAS_PATH.match(url.path)
    if not match or any(not _UTM_ONLY.match(k) for k, _ in url.query):
        return None
    return f"{match.group(1)}/{match.group(2)}"


def aggregator_posting_id(raw: str) -> tuple[str, str] | None:
    """(domain, posting id) for the aggregators whose id shape is verified (LinkedIn, Indeed, Jobicy)."""
    url = parse_url(raw)
    if url is None:
        return None
    domain = _aggregator_domain(url.host)
    if domain == "linkedin.com":
        job_id = linkedin_path_job_id(url)
    elif domain == "indeed.com":
        jk = _first(url, "jk")
        jk = jk if jk is not None else _first(url, "vjk")
        job_id = jk if jk and _ID_PARAM.match(jk) else None
    elif domain == "himalayas.app":
        job_id = _himalayas_id(url)
    elif domain == "jobicy.com":
        match = re.match(r"^/jobs/(\d+)-[^/]+/?$", url.path)
        job_id = match.group(1) if match else None
    else:
        job_id = None
    return (domain, job_id) if domain and job_id else None


def language_subtag(value: str) -> str:
    value = (value or "").strip()
    return re.split(r"[-_]", value, maxsplit=1)[0].lower() if value else ""


def posting_language_key(raw: str) -> tuple[str, str]:
    """(key without language parameters, language subtag): two language versions of one URL stay distinct."""
    url = parse_url(raw)
    if url is None:
        return normalize_url(raw), ""
    language = ""
    remaining: list[tuple[str, str]] = []
    for name, value in url.query:
        if name.lower() in LANGUAGE_PARAMS:
            language = language or language_subtag(value)
        else:
            remaining.append((name, value))
    url.query = remaining
    return normalize_url(url.serialize(with_fragment=True)), language
