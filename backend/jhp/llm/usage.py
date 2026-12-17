"""GET /api/usage: running spend figures. Every amount is an estimate (tokens x the catalog price table)."""
from __future__ import annotations

from contracts.models import UsageSummary
from contracts.ports import SettingsRepo

from jhp.llm.ledger import UsageLedger


class UsageService:
    def __init__(self, ledger: UsageLedger, settings: SettingsRepo) -> None:
        self._ledger = ledger
        self._settings = settings

    def summary(self) -> UsageSummary:
        today_usd, today_tokens = self._ledger.today()
        month_usd, month_tokens = self._ledger.month()
        return UsageSummary(today_usd=round(today_usd, 6), month_usd=round(month_usd, 6), today_tokens=today_tokens,
                            month_tokens=month_tokens, caps=self._settings.get().ai.caps)
