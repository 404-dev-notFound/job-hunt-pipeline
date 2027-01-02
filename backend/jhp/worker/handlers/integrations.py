"""Worker handlers for WP9 task kinds and the AlertsSource used by the pipeline's `alerts` step.

`HANDLERS` follows the WP6 registry (`(ctx: TaskContext, payload)`); a handler returns a small JSON-able dict (no
secrets) or raises TaskFailed (IntegrationTaskError is one; `code` is stored as tasks.error_code). The wiring
(WP11) provides a HandlerContext as `Services.integrations`. All network access goes through the SafeFetcher the
context builds per purpose (worker egress only) or through the ScannerClient (fetch_url).
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from contracts.models import NormalizedPosting, TaskKind
from contracts.ports import ScannerClient
from jhp.integrations.alerts_rss import AlertsRssSource
from jhp.integrations.apollo import ApolloError, ApolloLimits, ApolloService
from jhp.integrations.gmail import GmailError, GmailIntegration
from jhp.integrations.postings import client_id_for
from jhp.integrations.safe_http import FetchError, SafeFetcher
from jhp.integrations.store import InboxWriter, IntegrationsStore, NetworkLog
from jhp.integrations.urls import clean_https_url
from jhp.integrations.wiring import IntegrationServices
from jhp.worker.registry import TaskContext, TaskFailed

GOOGLE_HOSTS = frozenset({"oauth2.googleapis.com", "gmail.googleapis.com"})
APOLLO_HOSTS = frozenset({"api.apollo.io"})
ALERTS_STEP_LIMIT = 200  # jhp.pipeline.discover.MAX_ALERT_POSTINGS: the alerts step ingests no more than this per run


log = logging.getLogger("jhp.worker")


class IntegrationTaskError(TaskFailed):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(code)
        self.args = (message,)


@dataclass
class HandlerContext:
    services: IntegrationServices
    fetcher_for: Callable[[str], SafeFetcher]  # purpose ("gmail", "rss", "apollo") -> fetcher with host log
    scanner: ScannerClient
    apollo_limits: ApolloLimits = field(default_factory=ApolloLimits.load_default)


def default_fetcher_factory(services: IntegrationServices) -> Callable[[str], SafeFetcher]:
    """Production fetchers: system DNS, host allow-lists for Google and Apollo, network_log rows per call."""
    def build(purpose: str) -> SafeFetcher:
        allowed = {"gmail": GOOGLE_HOSTS, "apollo": APOLLO_HOSTS}.get(purpose)
        return SafeFetcher(allowed_hosts=allowed, netlog=NetworkLog(services.engine, services.clock), purpose=purpose)
    return build


# ----------------------------------------------------------------------------------------------- fetch_url (T0)

def _posting_from_scanner(response) -> NormalizedPosting:
    job = response.job
    return NormalizedPosting(
        origin="url", source_id=None, source_label="Pasted URL", title=job.title, company=job.company, url=job.url,
        apply_url=job.applyUrl, location=job.location, country=job.country, workplace=job.workplaceType,
        remote_scope=job.remoteScope, posted_at=job.postedAt, closes_at=job.closesAt, requisition_id=job.requisitionId,
        listing_identity=job.listingIdentity, salary=job.salary, language=job.language,
        description_text=job.descriptionText, description_html_raw=job.descriptionHtmlRaw, trust=job.trust)


def handle_fetch_url(payload: dict[str, Any], ctx: HandlerContext) -> dict[str, Any]:
    url = clean_https_url(payload.get("url") if isinstance(payload.get("url"), str) else None)
    if url is None:
        raise IntegrationTaskError("bad_url", "The URL is not a public https URL.")
    try:
        response = ctx.scanner.fetch_posting(url)
    except Exception as error:  # the scanner client raises its own transport/protocol errors
        raise IntegrationTaskError("fetch_failed", "The scanner could not fetch that page.") from error
    netlog = NetworkLog(ctx.services.engine, ctx.services.clock)
    for hit in response.fetch_meta.hosts:
        netlog.add("job_source", hit.host, hit.status, hit.bytes)
    posting = _posting_from_scanner(response)
    queued = InboxWriter(ctx.services.engine, ctx.services.clock).add(posting, client_id_for("url", posting.url))
    return {"queued": queued, "origin": "url"}


# ----------------------------------------------------------------------------------------------- gmail, apollo

def _gmail(ctx: HandlerContext) -> GmailIntegration:
    return GmailIntegration(ctx.services, ctx.fetcher_for("gmail"))


def handle_gmail_exchange(payload: dict[str, Any], ctx: HandlerContext) -> dict[str, Any]:
    state_id = payload.get("state_id")
    if not isinstance(state_id, str) or len(state_id) != 64:
        raise IntegrationTaskError("bad_payload", "Missing sign-in reference.")
    try:
        _gmail(ctx).exchange(state_id)
    except GmailError as error:
        raise IntegrationTaskError("gmail_error", str(error)) from error
    return {"connected": True}


def handle_gmail_revoke(_payload: dict[str, Any], ctx: HandlerContext) -> dict[str, Any]:
    _gmail(ctx).revoke()
    return {"disconnected": True}


def handle_test_apollo(_payload: dict[str, Any], ctx: HandlerContext) -> dict[str, Any]:
    service = ApolloService(ctx.services, ctx.fetcher_for("apollo"), ctx.apollo_limits)
    try:
        outcome = service.test_key()
    except ApolloError as error:
        raise IntegrationTaskError("no_key", str(error)) from error
    return {"status": outcome.status, "http_status": outcome.http_status, "detail": outcome.detail}


def _handler_context(ctx: TaskContext) -> HandlerContext:
    found = getattr(ctx.services, "integrations", None)
    if not isinstance(found, HandlerContext):
        raise TaskFailed("integrations_unavailable")
    return found


def fetch_url(ctx: TaskContext, payload: dict[str, Any]) -> dict[str, Any]:
    return handle_fetch_url(payload, _handler_context(ctx))


def gmail_exchange(ctx: TaskContext, payload: dict[str, Any]) -> dict[str, Any]:
    return handle_gmail_exchange(payload, _handler_context(ctx))


def gmail_revoke(ctx: TaskContext, payload: dict[str, Any]) -> dict[str, Any]:
    return handle_gmail_revoke(payload, _handler_context(ctx))


def check_apollo_key(ctx: TaskContext, payload: dict[str, Any]) -> dict[str, Any]:
    return handle_test_apollo(payload, _handler_context(ctx))


HANDLERS = {
    TaskKind.FETCH_URL: fetch_url,
    TaskKind.GMAIL_EXCHANGE: gmail_exchange,
    TaskKind.GMAIL_REVOKE: gmail_revoke,
    TaskKind.TEST_APOLLO: check_apollo_key,
}


# ----------------------------------------------------------------------------------------------- alerts step

@dataclass
class AlertsPollResult:
    rss_queued: int = 0
    gmail_queued: int = 0
    rss_errors: list[str] = field(default_factory=list)
    gmail_error: str | None = None


def poll_alerts(ctx: HandlerContext) -> AlertsPollResult:
    """The pipeline's alerts step: Google Alerts feeds, then Gmail. One failing source never stops the other."""
    result = AlertsPollResult()
    store = IntegrationsStore(ctx.services.engine, ctx.services.clock)
    alerts = store.get("alerts")
    if alerts and alerts.config.get("enabled") and alerts.config.get("feeds"):
        source = AlertsRssSource(ctx.fetcher_for("rss"), InboxWriter(ctx.services.engine, ctx.services.clock))
        polled = source.poll_into_inbox(list(alerts.config["feeds"]))
        result.rss_queued, result.rss_errors = polled.queued, polled.errors
    try:
        result.gmail_queued = _gmail(ctx).poll().queued
    except (GmailError, FetchError) as error:
        result.gmail_error = str(error)
    except Exception as error:
        result.gmail_error = type(error).__name__
    return result


class AlertsSourceImpl:
    """contracts.ports.AlertsSource: Google Alerts feeds plus Gmail alert mails, as postings for the pipeline.

    The pipeline ingests what `poll` returns, up to ALERTS_STEP_LIMIT. Gmail postings beyond that are queued in `inbox`
    (the pipeline's next step works it off) before the Gmail position moves on, because those mails are not read again;
    a feed is simply polled again. One failing source never stops the other; failures are visible in the integration
    status and the network log.
    """

    def __init__(self, ctx: HandlerContext) -> None:
        self._ctx = ctx

    def poll(self) -> list[NormalizedPosting]:
        ctx = self._ctx
        self.last_counts: dict[str, int] = {}
        postings: list[NormalizedPosting] = []
        # One source failing, for any reason, must never take the other down: each is isolated and only the
        # exception class is logged (messages can carry URLs or response text).
        try:
            alerts = IntegrationsStore(ctx.services.engine, ctx.services.clock).get("alerts")
            if alerts and alerts.config.get("enabled") and alerts.config.get("feeds"):
                source = AlertsRssSource(ctx.fetcher_for("rss"), InboxWriter(ctx.services.engine, ctx.services.clock))
                postings.extend(source.poll(list(alerts.config["feeds"])))
        except Exception as error:
            log.warning("alerts: RSS source failed (%s)", type(error).__name__)
        try:
            room = max(0, ALERTS_STEP_LIMIT - len(postings))
            inbox = InboxWriter(ctx.services.engine, ctx.services.clock)

            def queue_overflow(found: list[NormalizedPosting]) -> None:
                for posting in found[room:]:
                    inbox.add(posting, client_id_for("gmail", posting.url))

            found, report = _gmail(ctx).read_new_postings(queue_overflow)
            postings.extend(found[:room])
            if report is not None:
                self.last_counts = {"gmail_checked": report.checked, "gmail_matches": report.sender_matches,
                                    "gmail_unsupported": report.unsupported, "gmail_unmatched": report.unmatched,
                                    "gmail_untrusted": report.untrusted, "gmail_postings": len(found[:room]),
                                    "gmail_waiting": report.waiting, "gmail_skipped": report.skipped}
        except Exception as error:
            self.last_counts["gmail_failed"] = 1
            log.warning("alerts: Gmail source failed (%s)", type(error).__name__)
        return postings


__all__ = ["HANDLERS", "HandlerContext", "IntegrationTaskError", "AlertsSourceImpl", "poll_alerts", "default_fetcher_factory"]
