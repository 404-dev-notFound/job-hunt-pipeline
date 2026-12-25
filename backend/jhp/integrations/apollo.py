"""Apollo contact finder (optional, API only, never spends on its own).

- `search_candidates` is People API Search: 0 credits, returns people who have an e-mail on file, no contact data.
- `reveal` is People Enrichment (1 credit for an e-mail): it runs ONLY with `confirmed=True`, i.e. an explicit
  user action for that one person. It never asks for phone numbers and never sets reveal_personal_emails.
- Caps: per run (RunBudget), per day (stored counters) and at most `max_per_company` revealed contacts per COMPANY
  (the job's `company_key`; jobs at the same company share the cap). A credit is RESERVED in one atomic
  compare-and-swap of the state row before the request and settled on every path after it, so concurrent reveals can
  never overspend. A refused or unsent request gives the credit back; when the request went out and no usable answer
  came back (timeout, broken body, crash), Apollo may have charged, so the credit stays counted and only the company
  slot is freed (after a crash: once the reservation is RESERVATION_TTL_S old). The per-minute/hour/day call
  windows are persisted in the same row, so they hold across tasks and restarts. A 402 or 429 stops the run; a 429
  `retry-after` is stored and honoured across restarts.
- `contacts_for` (the ApolloClient port) deliberately spends nothing: it returns contacts already revealed.
- Stored: Apollo person id, name, title, e-mail, LinkedIn URL and the credit used, through ContactsRepo.
  Not stored: phone numbers, raw payloads, the key (SecretStore only, header `x-api-key`, never in a URL).
"""
from __future__ import annotations

import json
import logging
import re
import secrets as token_source
import threading
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

from contracts import tables
from contracts.api_models import ContactCreate
from contracts.models import MAX_CONTACTS, SecretStatus
from contracts.ports import ApolloCaps
from jhp.integrations.safe_http import FetchError, SafeFetcher, never_sent
from jhp.integrations.store import IntegrationsStore, iso, parse_iso
from jhp.integrations.urls import clean_https_url
from jhp.integrations.wiring import IntegrationServices

log = logging.getLogger("jhp.worker")
CONFIG_PATH = Path(__file__).with_name("config") / "apollo_limits.json"
STATE_ROW = "apollo_state"
MAX_COMPANY_LEDGER = 200
DEFAULT_RETRY_S = 60
MAX_RETRY_S = 86400
RESERVATION_TTL_S = 600  # far longer than one request may take: an older open reservation belongs to a crashed process
_DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")
_EMAIL = re.compile(r"^[^@\s<>]{1,64}@[A-Za-z0-9.-]{1,189}\.[A-Za-z]{2,24}$")
_STATUS_BY_HTTP: dict[int, SecretStatus] = {401: "invalid_key", 403: "org_not_allowed", 402: "no_credit", 429: "rate_limited"}


class ApolloError(Exception):
    """A request was refused locally or by Apollo; the message is safe to show."""


class ApolloStopped(ApolloError):
    """Spending/calling must stop for this run (cap reached, 402, 429, local rate limit)."""


class ApolloUnconfirmed(ApolloError):
    """The request went out but no usable answer came back: Apollo may have charged for it."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"{reason}; the credit may have been charged, so it stays counted")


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
        self.reserved = 0
        self.stopped: str | None = None
        self._lock = threading.Lock()

    def try_reserve(self) -> bool:
        with self._lock:
            if self.spent + self.reserved >= self.caps.credits_per_run:
                return False
            self.reserved += 1
            return True

    def settle(self, used: int) -> None:
        with self._lock:
            self.reserved = max(0, self.reserved - 1)
            self.spent += used


_DAY = 86400


class ApolloService:
    def __init__(self, services: IntegrationServices, fetcher: SafeFetcher, limits: ApolloLimits) -> None:
        self._svc = services
        self._fetcher = fetcher
        self._limits = limits
        self._store = IntegrationsStore(services.engine, services.clock)

    def new_run(self, caps: ApolloCaps) -> RunBudget:
        return RunBudget(caps)

    # ----------------------------------------------------------------- state (always changed by compare-and-swap)
    def _now(self) -> float:
        return self._svc.clock.now().timestamp()

    def _rolled(self, state: dict[str, Any]) -> dict[str, Any]:
        """A copy of the stored state with the day rolled over and call stamps older than 24 h pruned."""
        today = self._svc.clock.now().strftime("%Y-%m-%d")
        out = dict(state)
        if out.get("day") != today:
            out["day"] = today
            out["credits_today"] = 0
        out.setdefault("credits_today", 0)
        out.setdefault("credits_total", 0)
        out["companies"] = dict(out.get("companies", {}))
        out["open"] = {}
        for reservation, entry in state.get("open", {}).items():
            if self._now() - entry["at"] <= RESERVATION_TTL_S:
                out["open"][reservation] = entry
            else:  # its process died: free the contact slot, but keep the credit (it may have been spent)
                self._free_slot(out["companies"], entry["company"])
        out["calls"] = [t for t in out.get("calls", []) if self._now() - t < _DAY]
        return out

    @staticmethod
    def _free_slot(companies: dict[str, int], company: str) -> None:
        companies[company] = max(0, int(companies.get(company, 0)) - 1)

    def _take_call(self, state: dict[str, Any]) -> None:
        """Honour a stored retry-after and take one slot in the minute/hour/day call windows, or raise ApolloStopped."""
        until = parse_iso(state.get("blocked_until"))
        if until and until > self._svc.clock.now():
            raise ApolloStopped(f"Apollo asked us to retry after {iso(until)}.")
        now = self._now()
        for window, name in ((60, "per_minute"), (3600, "per_hour"), (_DAY, "per_day")):
            if sum(1 for t in state["calls"] if now - t < window) >= self._limits.plan[name]:
                raise ApolloStopped(f"local rate limit ({name.replace('_', ' ')}) reached; try again later")
        state["calls"].append(now)

    def _admit_call(self) -> None:
        def mutate(raw: dict[str, Any]) -> dict[str, Any]:
            state = self._rolled(raw)
            self._take_call(state)
            return state

        self._store.update_atomic(STATE_ROW, mutate)

    def _reserve(self, company: str, budget: RunBudget, limit: int) -> str:
        """Atomically take one call, one credit (run and day cap) and one contact slot of the company; returns the
        reservation id for `_settle`. Raises ApolloStopped or ApolloError, with nothing taken, when one is exhausted."""
        reservation = token_source.token_hex(8)

        def mutate(raw: dict[str, Any]) -> dict[str, Any]:
            state = self._rolled(raw)
            self._take_call(state)
            if state["credits_today"] >= budget.caps.credits_per_day:
                raise ApolloStopped("credit cap for today (day) reached")
            companies = state["companies"]
            if int(companies.get(company, 0)) >= limit:
                raise ApolloError(f"At most {limit} contacts per company.")
            state["credits_today"] += 1
            companies[company] = int(companies.get(company, 0)) + 1
            if len(companies) > MAX_COMPANY_LEDGER:
                state["companies"] = dict(list(companies.items())[-MAX_COMPANY_LEDGER:])
            state["open"][reservation] = {"company": company, "at": self._now(), "day": state["day"]}
            return state

        if not budget.try_reserve():
            raise ApolloStopped("credit cap for this run reached")
        try:
            self._store.update_atomic(STATE_ROW, mutate)
        except BaseException:
            budget.settle(0)
            raise
        return reservation

    def _settle(self, reservation: str, budget: RunBudget, charged: bool, stored: bool) -> None:
        """Close a reservation: the credit is given back unless `charged`, the contact slot unless a contact was `stored`.
        Never raises: a busy database must hide neither the reveal's own error nor a paid contact. An entry that could
        not be closed keeps its credit counted and is reclaimed after RESERVATION_TTL_S."""
        def mutate(raw: dict[str, Any]) -> dict[str, Any]:
            state = self._rolled(raw)
            entry = state["open"].pop(reservation, None)
            if charged:
                state["credits_total"] += 1
            elif entry is not None and entry["day"] == state["day"]:
                state["credits_today"] = max(0, state["credits_today"] - 1)
            if entry is not None and not stored:
                self._free_slot(state["companies"], entry["company"])
            return state

        budget.settle(1 if charged else 0)
        try:
            self._store.update_atomic(STATE_ROW, mutate)
        except Exception as error:
            log.warning("apollo: could not settle a reservation (%s)", type(error).__name__)

    def _block_until(self, wait_s: int) -> None:
        until = iso(self._svc.clock.now() + timedelta(seconds=wait_s))
        try:
            self._store.update_atomic(STATE_ROW, lambda raw: {**self._rolled(raw), "blocked_until": until})
        except Exception as error:  # the run stops anyway; the caller must still see Apollo's answer
            log.warning("apollo: could not store the retry time (%s)", type(error).__name__)

    # ----------------------------------------------------------------- guards and transport
    def _key(self) -> str:
        key = self._svc.secrets.get("apollo")
        if not key:
            raise ApolloError("Add your Apollo API key first.")
        return key

    def _post(self, path: str, body: dict[str, Any], budget: RunBudget | None):
        if budget is not None and budget.stopped:
            raise ApolloStopped(budget.stopped)
        try:
            response = self._fetcher.post(self._limits.base_url + path, headers={"x-api-key": self._key(), "Accept": "application/json"},
                                          json=body)
        except FetchError as error:
            if budget is not None and not never_sent(error):
                raise ApolloUnconfirmed(f"no answer from Apollo ({error.code})") from error
            raise ApolloError(f"could not reach Apollo ({error.code})") from error
        if response.status in (402, 429):
            message = "Apollo reports no credits left (402)." if response.status == 402 else "Apollo rate limit hit (429)."
            if response.status == 429:
                retry = response.headers.get("retry-after", "")
                self._block_until(min(int(retry), MAX_RETRY_S) if retry.isdigit() else DEFAULT_RETRY_S)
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
        self._key()
        self._admit_call()
        body = {"q_organization_domains_list": [domain], "person_titles": list(self._limits.title_priority),
                "include_similar_titles": True, "per_page": self._limits.search_per_page, "page": 1}
        response = self._post(self._limits.search_path, body, None)
        if response.status != 200:
            raise ApolloError(f"Apollo search answered {response.status}.")
        try:
            people = json.loads(response.body.decode("utf-8")).get("people", [])
        except (ValueError, UnicodeError, AttributeError) as error:
            raise ApolloError("Apollo sent an unreadable answer.") from error
        found = [Candidate(str(p["id"])[:64], str(p.get("name") or "")[:200], str(p.get("title") or "")[:200])
                 for p in people if isinstance(p, dict) and p.get("id") and p.get("has_email") is True]
        return sorted(found, key=lambda c: self._rank(c.title))

    def _company_key(self, job_id: str) -> str:
        """Jobs at the same company share one cap: the job's company_key, or the job id itself when unknown."""
        with self._svc.engine.connect() as conn:
            row = conn.execute(select(tables.jobs.c.company_key).where(tables.jobs.c.job_id == job_id)).first()
        return f"company:{row[0]}" if row and row[0] else f"job:{job_id}"

    def _require_room(self, job_id: str) -> None:
        """Refuse before spending: a contact revealed for a full job could not be stored."""
        with self._svc.engine.connect() as conn:
            count = conn.execute(select(func.count()).select_from(tables.contacts).where(tables.contacts.c.job_id == job_id)).scalar_one()
        if count >= MAX_CONTACTS:
            raise ApolloError(f"This job already has {MAX_CONTACTS} contacts; remove one first.")

    def _enrich(self, person_id: str, budget: RunBudget) -> dict[str, Any]:
        response = self._post(self._limits.enrich_path, {"id": person_id, "reveal_personal_emails": False}, budget)
        if response.status != 200:
            if response.status in _STATUS_BY_HTTP:
                self._note_key_status(_STATUS_BY_HTTP[response.status], response.status)
            raise ApolloError(f"Apollo enrichment answered {response.status}.")
        try:
            person = json.loads(response.body.decode("utf-8")).get("person") or {}
        except (ValueError, UnicodeError, AttributeError) as error:
            raise ApolloUnconfirmed("Apollo sent an unreadable answer") from error
        if not isinstance(person, dict):
            raise ApolloUnconfirmed("Apollo sent an unreadable answer")
        return person

    def _note_key_status(self, status: SecretStatus, http_status: int) -> None:
        try:
            self._svc.secrets.set_status("apollo", status, self._svc.clock.now(), str(http_status))
        except Exception as error:  # a note for the settings page only: Apollo's answer decides what happens next
            log.warning("apollo: could not store the key status (%s)", type(error).__name__)

    def reveal(self, job_id: str, person_id: str, confirmed: object, budget: RunBudget) -> int:
        """Reveal one person's e-mail (1 credit). `confirmed` must be exactly True: it is the user's click."""
        if confirmed is not True:
            raise ApolloError("Revealing a contact spends a credit and needs your explicit confirm.")
        contacts = self._svc.contacts
        if contacts is None:
            raise ApolloError("Contacts are not available yet.")
        self._key()
        if budget.stopped:
            raise ApolloStopped(budget.stopped)
        self._require_room(job_id)
        reservation = self._reserve(self._company_key(job_id), budget, min(self._limits.max_per_company, budget.caps.max_per_company))
        charged, stored = True, False  # until Apollo's answer says otherwise, assume the credit is gone
        try:
            person = self._enrich(person_id, budget)
            email = str(person.get("email") or "")
            email = email if _EMAIL.match(email) else ""
            charged = bool(email)  # Apollo charges only when it returns an e-mail
            contact_id = contacts.add(job_id, _contact(person, email), "apollo", apollo_person_id=person_id[:64], credit_used=int(charged))
            stored = charged  # a contact without an e-mail cost nothing and takes no slot
            return contact_id
        except ApolloUnconfirmed:
            raise
        except ApolloError:
            charged = False  # Apollo refused, or the request never left
            raise
        finally:
            self._settle(reservation, budget, charged=charged, stored=stored)

    def contacts_for(self, job_id: str, caps: ApolloCaps) -> list[int]:
        """ApolloClient port. Spends nothing: returns the Apollo contacts already revealed for this job."""
        with self._svc.engine.connect() as conn:
            return [r[0] for r in conn.execute(select(tables.contacts.c.id).where(
                tables.contacts.c.job_id == job_id, tables.contacts.c.source == "apollo"))]


def _contact(person: dict[str, Any], email: str) -> ContactCreate:
    return ContactCreate(name=str(person.get("name") or "Unknown")[:200] or "Unknown", title=(str(person.get("title") or "")[:200] or None),
                         email=email or None, linkedin_url=clean_https_url(str(person.get("linkedin_url") or "")))
