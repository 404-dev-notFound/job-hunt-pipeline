"""Runbook step 7: prepare the top jobs. PREPARE ONLY: nothing is applied, sent, connected or submitted.

Per job, in order: prepare_folder, tailor_cv, answers, cover, apollo_contacts, outreach, finalize_job. Each is its own
idempotent run_steps row, so a crashed run resumes after the last finished step and never redoes paid work.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from contracts.api_models import DocumentCreate, SseJobUpdated
from contracts.models import USER_OWNED
from contracts.ports import ApolloCaps
from jhp.pipeline import folders
from jhp.pipeline.launch_pack import build_launch_html
from jhp.pipeline.ports import JobView
from jhp.pipeline.services import Services, acall
from jhp.pipeline.steps import Skip, StepRunner

MAX_ANSWERS_BYTES = 200_000
LAUNCH_FILE = "launch.html"


def _eligible(view: JobView | None) -> str | None:
    if view is None:
        return "job_missing"
    if view.status in USER_OWNED:
        return "user_owned"
    if view.status == "Ready to review" and view.prepared_at is not None:
        return "already_prepared"
    return None


def _read_text(path: Path) -> str | None:
    try:
        if path.is_file() and path.stat().st_size <= MAX_ANSWERS_BYTES:
            return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return None


def _atomic_write(path: Path, text: str) -> bytes:
    data = text.encode("utf-8")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return data


def write_launch_page(svc: Services, view: JobView, folder_name: str) -> None:
    """launch.html from the job's current drafts, contacts and CV; a new document row only when the page changed."""
    folder = folders.ensure_folder(svc.workspace, folder_name)
    docs = svc.reads.documents(view.job_id)
    cv_href = next((Path(d.path).name for d in reversed(docs) if d.kind == "tailored_pdf" and d.path.startswith(folder_name + "/")), None)
    html = build_launch_html(view, svc.reads.contacts(view.job_id), _read_text(folder / "answers.md"), cv_href)
    data = _atomic_write(folder / LAUNCH_FILE, html)
    digest = hashlib.sha256(data).hexdigest()
    if not any(d.kind == "launch_html" and d.sha256 == digest for d in docs):
        svc.documents.add(DocumentCreate(job_id=view.job_id, kind="launch_html", path=f"{folder_name}/{LAUNCH_FILE}", sha256=digest,
                                         size=len(data), mime="text/html"))


class JobPreparer:
    """Prepares one job; the instance holds only values derivable from the database and the folder."""

    def __init__(self, ctx: StepRunner, view: JobView) -> None:
        self.ctx, self.view = ctx, view
        self.job_id = view.job_id
        self.folder = folders.application_folder(view.job_id, view.company, view.role)
        self.base_used = False

    async def _step(self, name: str, body, ai: bool = False):
        return await self.ctx.step(name, body, job_id=self.job_id, kind="job", ai=ai)

    async def run(self) -> tuple[str, str | None]:
        """Returns (status, error_code) for the outer prepare row."""
        for name, body, ai in (
            ("prepare_folder", self._make_folder, False),
            ("tailor_cv", self._tailor, True),
            ("answers", self._answers, True),
        ):
            result = await self._step(name, body, ai)
            if result.status in ("failed", "budget_stopped"):
                return result.status, result.error_code
        for name, body, ai in (("cover", self._cover, True), ("apollo_contacts", self._apollo, False), ("outreach", self._outreach, True)):
            await self._step(name, body, ai)  # optional: a failure here never blocks the pack
        final = await self._step("finalize_job", self._finalize)
        if final.status in ("failed", "budget_stopped"):
            return final.status, final.error_code
        return ("skipped", final.error_code) if final.status == "skipped" else ("succeeded", None)

    def _make_folder(self) -> None:
        folders.ensure_folder(self.ctx.svc.workspace, self.folder)

    async def _tailor(self) -> None:
        result = await acall(self.ctx.svc.cv.build, self.job_id)
        self.base_used = result.base_used

    async def _answers(self) -> None:
        await acall(self.ctx.svc.drafts.answers, self.job_id)

    async def _cover(self):
        if not self.ctx.svc.profile.get().cover_letters_enabled:
            return Skip("cover_off")
        await acall(self.ctx.svc.drafts.cover, self.job_id)
        return None

    def _apollo(self):
        svc, ctx = self.ctx.svc, self.ctx
        settings = svc.settings.get().apollo
        if svc.apollo is None or not settings.enabled:
            return Skip("apollo_off")
        used = ctx.store.get_run(ctx.run.id).apollo_credits
        remaining = settings.credits_per_run - used
        if remaining <= 0:
            return Skip("apollo_run_cap")
        caps = ApolloCaps(credits_per_run=min(remaining, 10), credits_per_day=settings.credits_per_day, max_per_company=2)
        ids = set(svc.apollo.contacts_for(self.job_id, caps))
        credits = sum(c.credit_used for c in svc.reads.contacts(self.job_id) if c.id in ids)
        ctx.store.add_apollo_credits(ctx.run.id, credits)
        return None

    async def _outreach(self):
        pending = [c for c in self.ctx.svc.reads.contacts(self.job_id) if c.email and not c.email_body]
        if not pending:
            return Skip("no_contacts_to_draft")
        for contact in pending:
            await acall(self.ctx.svc.drafts.outreach, self.job_id, contact.id)
        return None

    def _finalize(self):
        svc = self.ctx.svc
        view = svc.reads.job_view(self.job_id)
        if view is None:
            return Skip("job_missing")
        if view.status in USER_OWNED:
            return Skip("user_owned")
        write_launch_page(svc, view, self.folder)
        now = svc.clock.now()
        if view.prepared_at is None:
            flag = view.cv_flag or ("base_used" if self.base_used else "tailored")
            svc.jobs.mark_prepared(self.job_id, flag, self.folder, now)
        if view.status != "Ready to review" and not svc.jobs.set_status(
                self.job_id, "Ready to review", "system", "prepared by the pipeline"):
            return Skip("user_owned")
        svc.events.emit(SseJobUpdated(type="job_updated", job_id=self.job_id, status="Ready to review"))
        return None


async def prepare(ctx: StepRunner) -> None:
    for state in ctx.store.open_steps(ctx.run.id, "prepare"):
        if state.exhausted:
            continue
        job_id = state.job_id
        row = ctx.store.begin_step(ctx.run.id, "prepare", job_id, "job", ctx.svc.clock.now())
        if row.done or row.exhausted:
            continue
        view = ctx.svc.reads.job_view(job_id)
        if ctx.run.dry_run:
            ctx.store.finish_step(row.id, "skipped", ctx.svc.clock.now(), error_code="dry_run")
            ctx.store.add_counts(ctx.run.id, {"dry_run_would_prepare": 1})
            continue
        reason = _eligible(view)
        if reason:
            ctx.store.finish_step(row.id, "skipped", ctx.svc.clock.now(), error_code=reason)
            continue
        status, code = await JobPreparer(ctx, view).run()
        ctx.store.finish_step(row.id, status, ctx.svc.clock.now(), error_code=code)
        if status == "succeeded":
            ctx.store.add_counts(ctx.run.id, {"prepared": 1})
        elif status == "failed":
            ctx.failures.append(f"prepare {job_id}: {code}")
