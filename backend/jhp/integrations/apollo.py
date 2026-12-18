"""Apollo contact finder (optional, API only, never spends on its own).

- `search_candidates` is People API Search: 0 credits, returns people who have an e-mail on file, no contact data.
- `reveal` is People Enrichment (1 credit for an e-mail): it runs ONLY with `confirmed=True`, i.e. an explicit
  user action for that one person. It never asks for phone numbers and never sets reveal_personal_emails.
- Caps: per run (RunBudget), per day (stored counters), at most 2 revealed contacts per job/company. A 402 or 429
  stops the run; a 429 `retry-after` is stored and honoured across restarts.
- `contacts_for` (the ApolloClient port) deliberately spends nothing: it returns contacts already revealed.
- Stored: Apollo person id, name, title, e-mail, LinkedIn URL and the credit used, through ContactsRepo.
  Not stored: phone numbers, raw payloads, the key (SecretStore only, header `x-api-key`, never in a URL).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select

from contracts import tables
from contracts.api_models import ContactCreate
from contracts.models import SecretStatus
from contracts.ports import ApolloCaps
from jhp.integrations.ingest_api import SlidingLimiter
from jhp.integrations.safe_http import FetchError, SafeFetcher
from jhp.integrations.store import IntegrationsStore, iso, parse_iso
from jhp.integrations.urls import clean_https_url
from jhp.integrations.wiring import IntegrationServices

CONFIG_PATH = Path(__file__).with_name("config") / "apollo_limits.json"
STATE_ROW = "apollo_state"
MAX_JOB_LEDGER = 200
DEFAULT_RETRY_S = 60
MAX_RETRY_S = 86400
_DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")
_EMAIL = re.compile(r"^[^@\s<>]{1,64}@[A-Za-z0-9.-]{1,189}\.[A-Za-z]{2,24}$")
_STATUS_BY_HTTP: dict[int, SecretStatus] = {401: "invalid_key", 403: "org_not_allowed", 402: "no_credit", 429: "rate_limited"}


class ApolloError(Exception):
    """A request was refused locally or by Apollo; the message is safe to show."""


class ApolloStopped(ApolloError):
    """Spending/calling must stop for this run (cap reached, 402, 429, local rate limit)."""


@dataclass(frozen=True)
class ApolloLimits:
    base_url: str
    search_path: str
    enrich_path: str
    plan: dict[str, int]
    max_per_company: int
    search_per_page: int
    title_priority: tuple[str, ...]

    @classmethod
    def default_dict(cls) -> dict[str, Any]:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))

    @classmethod
    def from_dict(cls, raw: dict[str, Any], plan: str | None = None) -> ApolloLimits:
        chosen = raw["plans"][plan or raw["default_plan"]]
        return cls(raw["base_url"], raw["search_path"], raw["enrich_path"], {k: int(chosen[k]) for k in ("per_minute", "per_hour", "per_day")},
                   int(raw["max_per_company"]), int(raw["search_per_page"]), tuple(raw["title_priority"]))

    @classmethod
    def load_default(cls) -> ApolloLimits:
        return cls.from_dict(cls.default_dict())


@dataclass(frozen=True)
class Candidate:
    person_id: str
    name: str
    title: str


@dataclass(frozen=True)
class KeyTestOutcome:
    status: SecretStatus
    http_status: int | None
    detail: str


class RunBudget:
    """Credits spent in one pipeline run; `stopped` flips on a 402/429 and ends all further calls of the run."""

    def __init__(self, caps: ApolloCaps) -> None:
        self.caps = caps
        self.spent = 0
        self.stopped: str | None = None


class ApolloService:
    def __init__(self, services: IntegrationServices, fetcher: SafeFetcher, limits: ApolloLimits) -> None:
        self._svc = services
        self._fetcher = fetcher
        self._limits = limits
        self._store = IntegrationsStore(services.engine, services.clock)
        self._windows = [(SlidingLimiter(limits.plan["per_minute"], 60), "minute"),
                         (SlidingLimiter(limits.plan["per_hour"], 3600), "hour"),
                         (SlidingLimiter(limits.plan["per_day"], 86400), "day")]

    # ----------------------------------------------------------------- state
    def _state(self) -> dict[str, Any]:
        row = self._store.get(STATE_ROW)
        state = row.config if row else {}
        today = self._svc.clock.now().strftime("%Y-%m-%d")
        if state.get("day") != today:
            state = {**state, "day": today, "credits_today": 0}
        state.setdefault("credits_total", 0)
        state.setdefault("jobs", {})
        return state

    def _save(self, state: dict[str, Any]) -> None:
        jobs = state.get("jobs", {})
        if len(jobs) > MAX_JOB_LEDGER:
            state = {**state, "jobs": dict(list(jobs.items())[-MAX_JOB_LEDGER:])}
        self._store.put(STATE_ROW, state, status="internal")

    def new_run(self, caps: ApolloCaps) -> RunBudget:
        return RunBudget(caps)

    # ----------------------------------------------------------------- guards
    def _key(self) -> str:
        key = self._svc.secrets.get("apollo")
        if not key:
            raise ApolloError("Add your Apollo API key first.")
        return key

    def _check_not_blocked(self, state: dict[str, Any]) -> None:
        until = parse_iso(state.get("blocked_until"))
        if until and until > self._svc.clock.now():
            raise ApolloStopped(f"Apollo asked us to retry after {iso(until)}.")

    def _check_rate(self) -> None:
        now = self._svc.clock.now().timestamp()
        for limiter, name in self._windows:
            if limiter.acquire("apollo", now):
                raise ApolloStopped(f"local rate limit for the {name} reached; try again later")

    def _call(self, path: str, body: dict[str, Any], state: dict[str, Any], budget: RunBudget | None):
        self._check_not_blocked(state)
        if budget is not None and budget.stopped:
            raise ApolloStopped(budget.stopped)
        self._check_rate()
        try:
            response = self._fetcher.post(self._limits.base_url + path, headers={"x-api-key": self._key(), "Accept": "application/json"},
                                          json=body)
        except FetchError as error:
            raise ApolloError(f"could not reach Apollo ({error.code})") from error
        if response.status in (402, 429):
            message = "Apollo reports no credits left (402)." if response.status == 402 else "Apollo rate limit hit (429)."
            if response.status == 429:
                retry = response.headers.get("retry-after", "")
                wait = min(int(retry), MAX_RETRY_S) if retry.isdigit() else DEFAULT_RETRY_S
                state["blocked_until"] = iso(self._svc.clock.now() + timedelta(seconds=wait))
                self._save(state)
            if budget is not None:
                budget.stopped = message
            raise ApolloStopped(message)
        return response

    # ----------------------------------------------------------------- operations
    def test_key(self) -> KeyTestOutcome:
        """One free People Search call (per_page=1): shows Apollo's real answer for this key and plan."""
        key = self._key()
        try:
            response = self._fetcher.post(self._limits.base_url + self._limits.search_path,
                                          headers={"x-api-key": key, "Accept": "application/json"}, json={"per_page": 1, "page": 1})
        except FetchError as error:
            self._svc.secrets.set_status("apollo", "network", self._svc.clock.now(), error.code)
            return KeyTestOutcome("network", None, f"could not reach Apollo ({error.code})")
        status: SecretStatus = "ok" if response.status == 200 else _STATUS_BY_HTTP.get(response.status, "network")
        self._svc.secrets.set_status("apollo", status, self._svc.clock.now(), None if status == "ok" else str(response.status))
        return KeyTestOutcome(status, response.status, "Apollo accepted the key." if status == "ok" else f"Apollo answered {response.status}.")

    def _rank(self, title: str) -> int:
        lowered = title.lower()
        hits = [i for i, word in enumerate(self._limits.title_priority) if word in lowered]
        return min(hits) if hits else len(self._limits.title_priority)

    def search_candidates(self, domain: str) -> list[Candidate]:
        """0 credits. Only people Apollo says have an e-mail; best-ranked titles first; no contact data."""
        domain = domain.strip().lower()
        if not _DOMAIN.match(domain):
            raise ApolloError("That is not a company domain.")
        state = self._state()
        body = {"q_organization_domains_list": [domain], "person_titles": list(self._limits.title_priority),
                "include_similar_titles": True, "per_page": self._limits.search_per_page, "page": 1}
        response = self._call(self._limits.search_path, body, state, None)
        if response.status != 200:
            raise ApolloError(f"Apollo search answered {response.status}.")
        try:
            people = json.loads(response.body.decode("utf-8")).get("people", [])
        except (ValueError, UnicodeError, AttributeError) as error:
            raise ApolloError("Apollo sent an unreadable answer.") from error
        found = [Candidate(str(p["id"])[:64], str(p.get("name") or "")[:200], str(p.get("title") or "")[:200])
                 for p in people if isinstance(p, dict) and p.get("id") and p.get("has_email") is True]
        return sorted(found, key=lambda c: self._rank(c.title))

    def _existing_for_job(self, job_id: str, state: dict[str, Any]) -> int:
        with self._svc.engine.connect() as conn:
            rows = conn.execute(select(tables.contacts.c.id).where(tables.contacts.c.job_id == job_id,
                                                                     tables.contacts.c.source == "apollo")).all()
        return max(len(rows), int(state["jobs"].get(job_id, 0)))

    def reveal(self, job_id: str, person_id: str, confirmed: object, budget: RunBudget) -> int:
        """Reveal one person's e-mail (1 credit). `confirmed` must be exactly True: it is the user's click."""
        if confirmed is not True:
            raise ApolloError("Revealing a contact spends a credit and needs your explicit confirm.")
        if self._svc.contacts is None:
            raise ApolloError("Contacts are not available yet.")
        state = self._state()
        if budget.spent >= budget.caps.credits_per_run:
            raise ApolloStopped("credit cap for this run reached")
        if state["credits_today"] >= budget.caps.credits_per_day:
            raise ApolloStopped("credit cap for today (day) reached")
        if self._existing_for_job(job_id, state) >= min(self._limits.max_per_company, budget.caps.max_per_company):
            raise ApolloError("At most 2 contacts per company.")
        response = self._call(self._limits.enrich_path, {"id": person_id, "reveal_personal_emails": False}, state, budget)
        if response.status != 200:
            if response.status in _STATUS_BY_HTTP:
                self._svc.secrets.set_status("apollo", _STATUS_BY_HTTP[response.status], self._svc.clock.now(), str(response.status))
            raise ApolloError(f"Apollo enrichment answered {response.status}.")
        try:
            person = json.loads(response.body.decode("utf-8")).get("person") or {}
        except (ValueError, UnicodeError, AttributeError) as error:
            raise ApolloError("Apollo sent an unreadable answer.") from error
        email = str(person.get("email") or "")
        email = email if _EMAIL.match(email) else ""
        credit = 1 if email else 0
        state["credits_today"] += credit
        state["credits_total"] += credit
        state["jobs"][job_id] = int(state["jobs"].get(job_id, 0)) + 1
        self._save(state)
        budget.spent += credit
        contact = ContactCreate(name=str(person.get("name") or "Unknown")[:200] or "Unknown", title=(str(person.get("title") or "")[:200] or None),
                                email=email or None, linkedin_url=clean_https_url(str(person.get("linkedin_url") or "")))
        return self._svc.contacts.add(job_id, contact, "apollo", apollo_person_id=person_id[:64], credit_used=credit)

    def contacts_for(self, job_id: str, caps: ApolloCaps) -> list[int]:
        """ApolloClient port. Spends nothing: returns the Apollo contacts already revealed for this job."""
        with self._svc.engine.connect() as conn:
            return [r[0] for r in conn.execute(select(tables.contacts.c.id).where(
                tables.contacts.c.job_id == job_id, tables.contacts.c.source == "apollo"))]
