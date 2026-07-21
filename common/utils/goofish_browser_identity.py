"""Canonical browser identity used by Goofish HTTP and IM requests.

Keep the token request, WebSocket registration and captcha URL refresh on one
coherent Chrome major version.  The value is configurable because Chrome is
updated independently from this repository.
"""

from __future__ import annotations

import os


DEFAULT_CHROME_MAJOR = 149


def chrome_major() -> int:
    """Return the configured stable Chrome major, with a bounded fallback."""
    raw = os.getenv("GOOFISH_CHROME_MAJOR", str(DEFAULT_CHROME_MAJOR)).strip()
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_CHROME_MAJOR
    return value if 100 <= value <= 999 else DEFAULT_CHROME_MAJOR


def browser_user_agent() -> str:
    """Windows Chrome UA used by the account's normal browser session."""
    major = chrome_major()
    return (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        f"Chrome/{major}.0.0.0 Safari/537.36"
    )


def sec_ch_ua() -> str:
    """Client hint matching :func:`browser_user_agent`."""
    major = chrome_major()
    return (
        f'"Not;A=Brand";v="99", "Google Chrome";v="{major}", '
        f'"Chromium";v="{major}"'
    )


def dingtalk_user_agent() -> str:
    """IM registration UA whose embedded Chrome version matches HTTP."""
    major = chrome_major()
    return (
        f"{browser_user_agent()} DingTalk(2.1.5) OS(Windows/10) "
        f"Browser(Chrome/{major}.0.0.0) DingWeb/2.1.5 "
        "IMPaaS DingWeb/2.1.5"
    )
