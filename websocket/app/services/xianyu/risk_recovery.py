"""Small, non-persistent state helpers for token-risk recovery.

The browser may report that a visual challenge completed without the upstream
service accepting the account.  These helpers deliberately treat a changed x5
cookie and a successful token request as separate facts.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Callable


def x5_cookie_changes(existing: dict[str, str], returned: dict[str, str]) -> list[str]:
    """Return only x5-family cookies which are new or changed.

    Cookie values are intentionally not returned or logged.
    """
    changed: list[str] = []
    for name, value in (returned or {}).items():
        normalized = str(name).lower()
        if not (normalized.startswith("x5") or "x5sec" in normalized):
            continue
        if existing.get(name) != value:
            changed.append(str(name))
    return changed


@dataclass
class RiskRecoveryPolicy:
    """Bound repeated risk recovery attempts for one in-memory account worker."""

    base_delay_seconds: float = 30.0
    max_delay_seconds: float = 900.0
    max_failures: int = 3
    jitter_ratio: float = 0.2
    random_value: Callable[[], float] = random.random
    failure_count: int = 0
    cooldown_until: float = 0.0
    credential_fingerprint: str | None = None

    def _reset_for_new_credentials(self, credential_fingerprint: str) -> None:
        if self.credential_fingerprint != credential_fingerprint:
            self.failure_count = 0
            self.cooldown_until = 0.0
            self.credential_fingerprint = credential_fingerprint

    def can_attempt(self, *, now: float, credential_fingerprint: str) -> bool:
        self._reset_for_new_credentials(credential_fingerprint)
        return self.failure_count < self.max_failures and now >= self.cooldown_until

    def requires_manual_recovery(self, *, credential_fingerprint: str) -> bool:
        self._reset_for_new_credentials(credential_fingerprint)
        return self.failure_count >= self.max_failures

    def register_failure(self, *, now: float, credential_fingerprint: str) -> float:
        self._reset_for_new_credentials(credential_fingerprint)
        self.failure_count = min(self.failure_count + 1, self.max_failures)
        delay = min(
            self.max_delay_seconds,
            self.base_delay_seconds * (2 ** max(0, self.failure_count - 1)),
        )
        jitter = delay * self.jitter_ratio * max(0.0, min(1.0, float(self.random_value())))
        delay += jitter
        self.cooldown_until = now + delay
        return delay

    def reset(self) -> None:
        self.failure_count = 0
        self.cooldown_until = 0.0
        self.credential_fingerprint = None

    def status(self, *, now: float, credential_fingerprint: str) -> str:
        if self.requires_manual_recovery(credential_fingerprint=credential_fingerprint):
            return "authentication_required"
        return "risk_cooldown" if not self.can_attempt(now=now, credential_fingerprint=credential_fingerprint) else "ready"
