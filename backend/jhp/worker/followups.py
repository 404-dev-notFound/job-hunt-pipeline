"""Draft due follow-ups and deliver only explicitly scheduled Gmail replies."""
from __future__ import annotations

import logging
from collections.abc import Callable

from contracts.ports import LLMError, SettingsRepo
from jhp.db.contacts_repo import SqlContactsRepo
from jhp.db.followups import FollowUps, Work
from jhp.drafts.service import DraftError, DraftService
from jhp.integrations.gmail_followups import DeliveryUncertain, GmailFollowUps
from jhp.integrations.gmail_oauth import GmailError
from jhp.integrations.safe_http import FetchError
from jhp.onboarding.privacy import PRIVACY_VERSION
from jhp.pipeline.services import acall

log = logging.getLogger("jhp.worker")


class FollowUpWorker:
    def __init__(self, repo: FollowUps, contacts: SqlContactsRepo, drafts: DraftService, gmail: GmailFollowUps,
                 settings: SettingsRepo, reset_budget: Callable[[], None]) -> None:
        self.repo, self.contacts, self.drafts = repo, contacts, drafts
        self.gmail, self.settings, self.reset_budget = gmail, settings, reset_budget

    async def tick(self) -> None:
        work = await acall(self.repo.claim_due)
        if work is None:
            return
        try:
            await self._prepare(work)
        except (DraftError, LLMError) as exc:
            await acall(self.repo.transition, work, "drafting", "failed", error_code=exc.code)
        except (GmailError, FetchError, LookupError, ValueError):
            await acall(self.repo.transition, work, "drafting", "failed", error_code="gmail_thread_unavailable")
        except Exception as exc:
            log.warning("follow-up preparation failed (%s)", type(exc).__name__)
            await acall(self.repo.transition, work, "drafting", "failed", error_code="followup_failed")

    async def _prepare(self, work: Work) -> None:
        if self.settings.get().privacy_ack_version != PRIVACY_VERSION:
            await acall(self.repo.transition, work, "drafting", "failed", error_code="privacy_not_acknowledged")
            return
        target = work.followup
        contact = await acall(self.contacts.get, target.contact_id) if target.contact_id else None
        if contact is None:
            await acall(self.repo.transition, work, "drafting", "cancelled", error_code="contact_removed")
            return
        access = None
        if target.channel == "gmail":
            if not contact.email or not work.gmail_message_id:
                raise GmailError("The scheduled Gmail contact is incomplete.")
            access = await acall(self.gmail.access_for_sending)
            thread = await acall(self.gmail.check_thread, access, work.gmail_message_id, contact.email)
            if thread.continued:
                await acall(self.repo.transition, work, "drafting", "replied")
                return

        self.reset_budget()
        body = await self.drafts.follow_up(target.job_id, contact.id)
        if access is None:
            await acall(self.repo.transition, work, "drafting", "draft_ready", draft_body=body)
            return

        thread = await acall(self.gmail.check_thread, access, work.gmail_message_id, contact.email)
        if thread.continued:
            await acall(self.repo.transition, work, "drafting", "replied", draft_body=body)
            return
        await acall(self.gmail.require_sending_enabled)
        if not await acall(self.repo.transition, work, "drafting", "sending", draft_body=body):
            return
        try:
            await acall(self.gmail.send_reply, access, thread, body)
        except GmailError as exc:
            state = "delivery_unknown" if isinstance(exc, DeliveryUncertain) else "failed"
            code = "gmail_send_unconfirmed" if state == "delivery_unknown" else "gmail_send_rejected"
            await acall(self.repo.transition, work, "sending", state, error_code=code)
        except Exception as exc:
            log.warning("follow-up delivery could not be confirmed (%s)", type(exc).__name__)
            await acall(self.repo.transition, work, "sending", "delivery_unknown", error_code="gmail_send_unconfirmed")
        else:
            await acall(self.repo.transition, work, "sending", "sent")
