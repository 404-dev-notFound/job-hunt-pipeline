"""T0 intake services used by the API routers: .eml and CSV import, paste text, paste URL.

Everything lands in `inbox` (idempotent on client_id) or, for a URL, as a `fetch_url` task that the worker
runs through the scanner's fetch-posting (robots, SSRF guard and size caps live there). No network access here.
"""
from __future__ import annotations

from sqlalchemy import Engine

from contracts.api_models import ImportResult, PasteAccepted
from contracts.models import TaskKind
from contracts.ports import Clock
from jhp.integrations.csv_import import parse_csv
from jhp.integrations.email_alerts import AlertTemplates, parse_alert_mail
from jhp.integrations.eml import EmlRejected, parse_eml
from jhp.integrations.paste import posting_from_text
from jhp.integrations.postings import client_id_for
from jhp.integrations.store import InboxWriter, SystemClock, TaskQueue
from jhp.integrations.urls import clean_https_url

MAX_EML_FILES = 20
MAX_ERRORS = 50


class SourceImporter:
    def __init__(self, engine: Engine, clock: Clock | None = None, templates: AlertTemplates | None = None) -> None:
        clock = clock or SystemClock()
        self._inbox = InboxWriter(engine, clock)
        self._tasks = TaskQueue(engine, clock)
        self._templates = templates

    def _queue(self, postings: list, accepted_ids: set[str] | None = None) -> int:
        queued = 0
        for posting in postings:
            if self._inbox.add(posting, client_id_for(posting.origin, posting.url)):
                queued += 1
        return queued

    def import_eml(self, files: list[tuple[str, bytes]]) -> ImportResult:
        """`files` are (display name, raw bytes). A file that yields no postings counts as rejected."""
        accepted = rejected = 0
        errors: list[str] = []
        for index, (_name, data) in enumerate(files[:MAX_EML_FILES], start=1):
            try:
                postings = parse_alert_mail(parse_eml(data), origin="import", templates=self._templates)
            except EmlRejected as error:
                rejected += 1
                errors.append(f"file {index}: {error}"[:200])
                continue
            if not postings:
                rejected += 1
                errors.append(f"file {index}: no job links recognised for this sender")
                continue
            accepted += self._queue(postings)
        for skipped in range(len(files) - MAX_EML_FILES):
            rejected += 1
            if skipped == 0:
                errors.append(f"only the first {MAX_EML_FILES} files are read per import")
        return ImportResult(accepted=accepted, rejected=rejected, errors=errors[:MAX_ERRORS])

    def import_csv(self, data: bytes) -> ImportResult:
        try:
            postings, errors = parse_csv(data)
        except ValueError as error:
            return ImportResult(accepted=0, rejected=1, errors=[str(error)])
        return ImportResult(accepted=self._queue(postings), rejected=len(errors), errors=errors[:MAX_ERRORS])

    def paste_text(self, text: str) -> PasteAccepted:
        posting = posting_from_text(text)
        # The same text twice is one paste; a corrected or longer text for the same link is a new one.
        client_id = client_id_for(posting.origin, f"{posting.url}\n{posting.description_text}")
        self._inbox.add(posting, client_id)
        return PasteAccepted(status="queued", inbox_id=self._inbox.inbox_id(client_id))

    def paste_url(self, url: str) -> PasteAccepted:
        clean = clean_https_url(url)
        if clean is None:
            raise ValueError("url is not a public https URL")
        return PasteAccepted(status="queued", task_id=self._tasks.enqueue(TaskKind.FETCH_URL.value, {"url": clean}))
