"""Safe evidence helpers for captcha-issued credentials."""
from __future__ import annotations

from typing import Mapping


def changed_x5sec_cookies(
    before: Mapping[str, str] | None,
    after: Mapping[str, str] | None,
) -> dict[str, str]:
    """Return only newly issued or changed ``x5sec`` cookies.

    Challenge inputs such as ``x5secdata``/``x5sectag`` and an unchanged
    profile cookie are not proof that the risk-control challenge was passed.
    Keeping this projection narrow also prevents a browser profile from
    overwriting unrelated, newer account cookies in the caller.
    """
    before_value = ""
    for name, value in (before or {}).items():
        if str(name).lower() == "x5sec":
            before_value = str(value or "")
            break

    changed: dict[str, str] = {}
    for name, value in (after or {}).items():
        if str(name).lower() != "x5sec":
            continue
        normalized_value = str(value or "")
        if normalized_value and normalized_value != before_value:
            changed[str(name)] = normalized_value
    return changed


def is_verification_url(url: str | None) -> bool:
    """Whether a URL is still inside the captcha/risk-control flow."""
    normalized = str(url or "").lower()
    return any(
        marker in normalized
        for marker in ("punish", "x5step=2", "action=captcha", "purecaptcha")
    )
