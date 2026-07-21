"""Database-backed runtime controls for captcha browsers."""
from __future__ import annotations

from typing import Any


BROWSER_HEADLESS_KEY = "captcha.browser_headless"
KEEP_CHALLENGE_OPEN_KEY = "captcha.keep_challenge_open"
USE_EXTERNAL_WSL_CHROME_KEY = "captcha.use_external_wsl_chrome"
EXTERNAL_WSL_CHROME_LOCK_ID = "__external_wsl_chrome__"
DEFAULT_MANUAL_TAKEOVER_SECONDS = 30.0


def parse_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    normalized = str(value).strip().lower()
    if normalized in {"true", "1", "yes", "on"}:
        return True
    if normalized in {"false", "0", "no", "off", ""}:
        return False
    return default


async def load_captcha_browser_runtime_config(
    *,
    default_headless: bool,
    default_manual_takeover_seconds: float,
) -> dict[str, bool | float]:
    """Resolve DB overrides while preserving deployment defaults when unset."""
    from common.db.session import async_session_maker
    from common.models.system_setting import SystemSetting
    from sqlalchemy import select

    values: dict[str, str] = {}
    try:
        async with async_session_maker() as session:
            rows = (
                await session.execute(
                    select(SystemSetting).where(
                        SystemSetting.key.in_(
                            [
                                BROWSER_HEADLESS_KEY,
                                KEEP_CHALLENGE_OPEN_KEY,
                                USE_EXTERNAL_WSL_CHROME_KEY,
                            ]
                        )
                    )
                )
            ).scalars().all()
        values = {row.key: (row.value or "") for row in rows}
    except Exception:
        # Runtime callers already have safe deployment defaults. A settings DB
        # outage must not silently flip a headless production browser to visible.
        values = {}

    use_external_wsl_chrome = parse_bool(
        values.get(USE_EXTERNAL_WSL_CHROME_KEY),
        False,
    )
    headless = False if use_external_wsl_chrome else parse_bool(
        values.get(BROWSER_HEADLESS_KEY),
        default_headless,
    )
    default_keep_open = float(default_manual_takeover_seconds or 0) > 0
    keep_open = parse_bool(
        values.get(KEEP_CHALLENGE_OPEN_KEY),
        default_keep_open,
    )
    if keep_open and not headless:
        manual_seconds = float(default_manual_takeover_seconds or 0)
        if manual_seconds <= 0:
            manual_seconds = DEFAULT_MANUAL_TAKEOVER_SECONDS
        manual_seconds = max(0.0, min(120.0, manual_seconds))
    else:
        manual_seconds = 0.0

    return {
        "headless": headless,
        "keep_challenge_open": keep_open,
        "manual_takeover_seconds": manual_seconds,
        "use_external_wsl_chrome": use_external_wsl_chrome,
    }
