"""Internal error type: an LLMError that also carries retry hints and what a failed call already spent.

Messages here are fixed strings per code: SDK exception text is never copied in, so a response body
or header that echoes request data cannot reach logs, task results or the UI.
"""
from __future__ import annotations

from datetime import datetime

from contracts.models import SecretStatus
from contracts.ports import LLMError, LLMErrorCode

from jhp.llm.catalog import Usage

RETRYABLE: frozenset[str] = frozenset({"rate_limited", "overloaded", "timeout", "network"})
BREAKER_CODES: frozenset[str] = frozenset({"invalid_key", "no_credit"})
# Stored (tasks, run_steps) instead of `bad_output` when the provider refused the request itself: the contract's error
# codes have no member for it, and `bad_output` would count against the job although nothing was answered.
PROVIDER_REJECTED = "provider_rejected"
QUOTA_EXHAUSTED = "quota_exhausted"  # the provider's requests-per-day limit; stored instead of `rate_limited`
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
        maybe_billed: bool = False,
        rejected: bool = False,
        unanswered: bool = False,
        quota_resets_at: datetime | None = None,
    ) -> None:
        super().__init__(code, message or GENERIC_MESSAGES[code])
        self.status: SecretStatus | None = status or _STATUS_FOR_CODE.get(code)
        self.retry_after = retry_after
        self.spent = spent
        self.spent_usd: float | None = None
        self.rejected = rejected  # the provider refused the request (HTTP 4xx): a bug of this app, nothing was generated
        self.model = model
        self.quota_resets_at = quota_resets_at  # set only when the daily limit is used up
        self.unanswered = unanswered  # the provider ran out of time on it (HTTP 504): safe to repeat, but maybe billed
        # The request may have reached the provider and been generated although no usable answer came back: it is booked at
        # its worst case (see Spender) and never sent again. A timeout always is.
        self.maybe_billed = maybe_billed or code == "timeout"

    @property
    def retryable(self) -> bool:
        return self.code in RETRYABLE and not self.maybe_billed

    def with_spent(self, spent: Usage, model: str, usd: float | None = None) -> ProviderError:
        error = ProviderError(self.code, str(self), status=self.status, retry_after=self.retry_after, spent=spent, model=model,
                             maybe_billed=self.maybe_billed, rejected=self.rejected,
                             unanswered=self.unanswered, quota_resets_at=self.quota_resets_at)
        error.spent_usd = usd
        return error


def request_rejected() -> ProviderError:
    return ProviderError("bad_output", "the provider rejected the request as invalid", rejected=True)


def stored_code(exc: LLMError) -> str:
    """The code to store for a failed step or task."""
    if isinstance(exc, ProviderError) and exc.rejected:
        return PROVIDER_REJECTED
    return QUOTA_EXHAUSTED if isinstance(exc, ProviderError) and exc.quota_resets_at else exc.code


# httpx and httpx2 use the same names. Only these prove that no request left this machine.
NEVER_SENT = frozenset({"ConnectError", "ConnectTimeout", "PoolTimeout", "ProxyError", "UnsupportedProtocol"})


def connection_failure(exc: BaseException | None) -> ProviderError:
    """`network` for a transport failure. Unless the connection was never made, the request may have been answered (a
    connection dropped mid-answer, a reply that cannot be read), so it counts as possibly billed."""
    never_sent = any(cls.__name__ in NEVER_SENT for cls in type(exc).__mro__)
    return ProviderError("network", maybe_billed=not never_sent)
