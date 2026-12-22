from datetime import timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient

from jhp.api.routers.usage import get_usage_service, router
from jhp.llm.ledger import UsageLedger
from jhp.llm.usage import UsageService
from tests.llm.helpers import FakeSettings, FixedClock


def record(ledger, cost, tokens=1000):
    ledger.record(run_step_id=None, provider="anthropic", model="claude-haiku-5-5", tier="triage",
                  tokens_in=tokens, tokens_out=0, tokens_cached=0, est_cost_usd=cost)


def service(engine, clock):
    return UsageService(UsageLedger(engine, clock), FakeSettings({"caps": {"usd_per_day": 2.0}}))


def test_today_and_month_totals_with_caps_and_estimate_flag(engine):
    clock = FixedClock()
    ledger = UsageLedger(engine, clock)
    record(ledger, 0.25)
    clock.current -= timedelta(days=1)  # yesterday: same month, not today
    record(ledger, 0.50)
    clock.current -= timedelta(days=40)  # an older month
    record(ledger, 9.0)
    clock.current += timedelta(days=41)
    summary = service(engine, clock).summary()
    assert (summary.today_usd, summary.month_usd) == (0.25, 0.75)
    assert (summary.today_tokens, summary.month_tokens) == (1000, 2000)
    assert summary.caps.usd_per_day == 2.0 and summary.is_estimate is True


def test_endpoint_serves_the_summary_and_is_503_until_wired(engine):
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    assert client.get("/api/usage").status_code == 503
    app.dependency_overrides[get_usage_service] = lambda: service(engine, FixedClock())
    body = client.get("/api/usage").json()
    assert body["is_estimate"] is True and body["today_usd"] == 0.0
