"""Circuit breaker: three consecutive auth/credit failures pause AI work via settings.ai.status."""
from __future__ import annotations

from contracts.models import SecretName, SecretStatus
from contracts.ports import Clock, LLMError, SecretStore, SettingsRepo

from jhp.llm.errors import BREAKER_CODES

THRESHOLD = 3
BLOCKING_STATUSES: frozenset[str] = frozenset({"invalid_key", "no_credit", "org_not_allowed"})
SECRET_FOR_PROVIDER: dict[str, SecretName] = {"anthropic": "ai:anthropic", "gemini": "ai:gemini",
                                              "claude_cli": "claude_bridge_token", "openai_compatible": "ai:openai_compatible"}


class CircuitBreaker:
    """Counts consecutive invalid_key/no_credit errors; any success resets the count. The scheduler (WP6)
    and the router read settings.ai.status, so a tripped breaker stops spending until the key is re-tested."""

    def __init__(self, settings: SettingsRepo, clock: Clock, secrets: SecretStore | None = None,
                 threshold: int = THRESHOLD) -> None:
        self._settings = settings
        self._clock = clock
        self._secrets = secrets
        self._threshold = threshold
        self._streak = 0

    @property
    def streak(self) -> int:
        return self._streak

    def on_success(self) -> None:
        self._streak = 0

    def on_error(self, error: LLMError, provider: str) -> bool:
        """Returns True when this error tripped the breaker."""
        if error.code not in BREAKER_CODES:
            return False
        self._streak += 1
        if self._streak < self._threshold:
            return False
        status: SecretStatus = "invalid_key" if error.code == "invalid_key" else "no_credit"
        self._settings.update_section("ai", {"status": status})
        name = SECRET_FOR_PROVIDER.get(provider)
        if self._secrets is not None and name is not None:
            self._secrets.set_status(name, status, self._clock.now(), error.code)
        return True
