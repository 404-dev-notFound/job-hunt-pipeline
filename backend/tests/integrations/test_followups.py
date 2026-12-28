import asyncio
import base64
from email import policy
from email.parser import BytesParser
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import insert

from contracts import tables
from contracts.api_models import ContactCreate, FollowUpSchedule
from contracts.models import Settings
from jhp.db.contacts_repo import SqlContactsRepo
from jhp.db.errors import ConflictError
from jhp.db.followups import FollowUps
from jhp.integrations.gmail_followups import DeliveryUncertain, GmailFollowUps
from jhp.integrations.gmail_oauth import GmailError
from jhp.onboarding.privacy import PRIVACY_VERSION
from jhp.worker.followups import FollowUpWorker

JOB = "J-0042"
NOW = datetime(2026, 12, 28, 12, tzinfo=UTC)


class Clock:
    current = NOW

    def now(self):
        return self.current


class Gmail:
    def __init__(self, checks=(), failure=None):
        self.results = iter(checks)
        self.failure = failure
        self.sent = []

    def access_for_sending(self):
        return "mock-access"

    def check_thread(self, access, message_id, recipient):
        assert access == "mock-access" and message_id == "<sent@mail.example>"
        assert recipient == "recruiter@example.com"
        return SimpleNamespace(continued=next(self.results))

    def require_sending_enabled(self):
        pass

    def send_reply(self, access, thread, body):
        self.sent.append(body)
        if self.failure:
            raise self.failure


class Drafts:
    def __init__(self):
        self.calls = []

    async def follow_up(self, job_id, contact_id):
        self.calls.append((job_id, contact_id))
        return "Hello, I am following up about the role."


@pytest.fixture
def setup(tmp_path):
    engine = tables.create_test_engine(tmp_path / "followups.db")
    with engine.begin() as conn:
        conn.execute(insert(tables.jobs).values(job_id=JOB, status="Applied", created_at=NOW.isoformat()))
    clock = Clock()
    contacts = SqlContactsRepo(engine, clock.now)
    contact = contacts.add(JOB, ContactCreate(name="Sam", email="recruiter@example.com"), "manual")
    repo = FollowUps(engine, clock.now)
    yield clock, contacts, contact, repo
    engine.dispose()


def run_due(setup, channel, gmail, *, cancel=False):
    clock, contacts, contact, repo = setup
    due = NOW + timedelta(days=2)
    follow = repo.schedule(JOB, FollowUpSchedule(contact_id=contact, due_at=due, channel=channel,
                                                gmail_message_id="<sent@mail.example>" if channel == "gmail" else None))
    assert follow.status == "scheduled"
    if cancel:
        repo.act(JOB, "replied")
    drafts = Drafts()
    settings = SimpleNamespace(get=lambda: Settings(privacy_ack_version=PRIVACY_VERSION))
    worker = FollowUpWorker(repo, contacts, drafts, gmail, settings, lambda: None)
    asyncio.run(worker.tick())
    assert not drafts.calls and not gmail.sent
    clock.current = due
    asyncio.run(worker.tick())
    asyncio.run(worker.tick())
    return repo.get(JOB), drafts.calls


def test_linkedin_draft_is_tracked_and_can_be_marked_sent(setup):
    gmail = Gmail()
    follow, calls = run_due(setup, "linkedin", gmail)
    assert follow.status == "draft_ready" and follow.draft_body.startswith("Hello")
    assert len(calls) == 1 and not gmail.sent
    _, contacts, contact, repo = setup
    assert repo.act(JOB, "sent").status == "sent"
    assert contacts.get(contact).contacted_at == follow.updated_at
    assert [event.action for event in repo.activities(JOB)] == [
        "follow_up.sent", "follow_up.draft_ready", "follow_up.drafting", "follow_up.scheduled",
    ]


@pytest.mark.parametrize(("checks", "drafted"), [((True,), False), ((False, True), True)])
def test_activity_in_gmail_thread_suppresses_send(setup, checks, drafted):
    gmail = Gmail(checks)
    follow, calls = run_due(setup, "gmail", gmail)
    assert follow.status == "replied" and bool(calls) == drafted and not gmail.sent


def test_manual_reply_before_due_prevents_linkedin_draft(setup):
    follow, calls = run_due(setup, "linkedin", Gmail(), cancel=True)
    assert follow.status == "replied" and not calls


@pytest.mark.parametrize(("failure", "state"), [(None, "sent"), (DeliveryUncertain(), "delivery_unknown")])
def test_gmail_delivery_attempt_is_never_repeated(setup, failure, state):
    gmail = Gmail((False, False), failure=failure)
    follow, calls = run_due(setup, "gmail", gmail)
    assert follow.status == state and len(calls) == len(gmail.sent) == 1
    if failure:
        repo = setup[-1]
        with pytest.raises(ConflictError):
            repo.schedule(JOB, FollowUpSchedule(contact_id=setup[2], due_at=NOW + timedelta(days=3),
                                                channel="gmail", gmail_message_id="<sent@mail.example>"))


def test_gmail_reply_contains_only_the_verified_recipient_and_stays_in_thread(monkeypatch):
    gmail = GmailFollowUps.__new__(GmailFollowUps)
    submitted = {}
    gmail._fetcher = SimpleNamespace(post=lambda _url, **kwargs: submitted.update(kwargs) or
                                     SimpleNamespace(status=200, body=b'{"id":"reply2","threadId":"thread1"}'))
    original = {
        "id": "first", "labelIds": ["SENT"],
        "payload": {"headers": [
            {"name": "To", "value": "Sam Example <recruiter@example.com>"},
            {"name": "Subject", "value": "Application"},
            {"name": "Message-ID", "value": "<sent@mail.example>"},
        ]},
    }

    def read(access, path, **query):
        assert access == "fake"
        if path == "/messages":
            assert query["q"] == "in:sent rfc822msgid:sent@mail.example"
            return {"messages": [{"id": "first", "threadId": "thread1"}]}
        assert path == "/threads/thread1" and query["format"] == "metadata"
        return {"messages": [original]}

    monkeypatch.setattr(gmail, "_api", read)
    monkeypatch.setattr(gmail, "require_sending_enabled", lambda: None)
    with pytest.raises(GmailError, match="recipient"):
        gmail.check_thread("fake", "<sent@mail.example>", "other@example.com")
    assert submitted == {}
    thread = gmail.check_thread("fake", "<sent@mail.example>", "recruiter@example.com")
    gmail.send_reply("fake", thread, "I am following up on the application.")
    assert submitted["json"]["threadId"] == "thread1"
    mime = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(submitted["json"]["raw"]))
    assert mime["To"] == "recruiter@example.com"
    assert mime["Subject"] == "Application" and mime["In-Reply-To"] == "<sent@mail.example>"
    assert mime["Cc"] is None and mime["Bcc"] is None
    assert mime.get_content().strip() == "I am following up on the application."
