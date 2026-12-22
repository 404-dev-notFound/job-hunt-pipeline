"""Internal error type: an LLMError that also carries retry hints and what a failed call already spent.

Messages here are fixed strings per code: SDK exception text is never copied in, so a response body
or header that echoes request data cannot reach logs, task results or the UI.
"""
from __future__ import annotations

from contracts.models import SecretStatus
from contracts.ports import LLMError, LLMErrorCode

from jhp.llm.catalog import Usage

RETRYABLE: frozenset[str] = frozenset({"rate_limited", "overloaded", "timeout", "network"})
BREAKER_CODES: frozenset[str] = frozenset({"invalid_key", "no_credit"})
GENERIC_MESSAGES: dict[str, str] = {
    "invalid_key": "the provider rejected the API key",
    "no_credit": "the provider account has no credit or hit its spend limit",
    "rate_limited": "the provider rate limit was hit",
    "overloaded": "the provider is overloaded or returned a server error",
    "timeout": "the provider call timed out",
    "bad_output": "the model output did not match the required schema",
    "budget_stopped": "the spend cap was reached",
    "network": "the provider could not be reached",
}
_STATUS_FOR_CODE: dict[str, SecretStatus] = {
    "invalid_key": "invalid_key",
    "no_credit": "no_credit",
    "rate_limited": "rate_limited",
    "overloaded": "network",
    "timeout": "network",
    "network": "network",
}


class ProviderError(LLMError):
    def __init__(
        self,
        code: LLMErrorCode,
        message: str = "",
        *,
        status: SecretStatus | None = None,
        retry_after: float | None = None,
        spent: Usage | None = None,
        model: str | None = None,
    ) -> None:
        super().__init__(code, message or GENERIC_MESSAGES[code])
        self.status: SecretStatus | None = status or _STATUS_FOR_CODE.get(code)
        self.retry_after = retry_after
        self.spent = spent
        self.model = model

    @property
    def retryable(self) -> bool:
        return self.code in RETRYABLE

    def with_spent(self, spent: Usage, model: str) -> ProviderError:
        return ProviderError(self.code, str(self), status=self.status, retry_after=self.retry_after, spent=spent, model=model)
