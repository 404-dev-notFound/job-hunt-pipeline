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
        maybe_billed: bool = False,
    ) -> None:
        super().__init__(code, message or GENERIC_MESSAGES[code])
        self.status: SecretStatus | None = status or _STATUS_FOR_CODE.get(code)
        self.retry_after = retry_after
        self.spent = spent
        self.model = model
        # The request may have reached the provider and been generated although no usable answer came back: it is booked at
        # its worst case (see Spender) and never sent again. A timeout always is.
        self.maybe_billed = maybe_billed or code == "timeout"

    @property
    def retryable(self) -> bool:
        return self.code in RETRYABLE and not self.maybe_billed

    def with_spent(self, spent: Usage, model: str) -> ProviderError:
        return ProviderError(self.code, str(self), status=self.status, retry_after=self.retry_after, spent=spent, model=model,
                             maybe_billed=self.maybe_billed)


# httpx and httpx2 use the same names. Only these prove that no request left this machine.
NEVER_SENT = frozenset({"ConnectError", "ConnectTimeout", "PoolTimeout", "ProxyError", "UnsupportedProtocol"})


def connection_failure(exc: BaseException | None) -> ProviderError:
    """`network` for a transport failure. Unless the connection was never made, the request may have been answered (a
    connection dropped mid-answer, a reply that cannot be read), so it counts as possibly billed."""
    never_sent = any(cls.__name__ in NEVER_SENT for cls in type(exc).__mro__)
    return ProviderError("network", maybe_billed=not never_sent)
