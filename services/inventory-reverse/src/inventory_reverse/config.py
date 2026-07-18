from __future__ import annotations

import os
import re
from decimal import Decimal, InvalidOperation
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


PROJECT_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class AppPaths:
    project_root: Path
    data_dir: Path
    exports_dir: Path
    db_path: Path

    def ensure(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.exports_dir.mkdir(parents=True, exist_ok=True)


def get_paths() -> AppPaths:
    data_dir = PROJECT_ROOT / "data"
    exports_dir = PROJECT_ROOT / os.getenv("INVENTORY_EXPORT_DIR", "exports")
    db_path = PROJECT_ROOT / os.getenv("INVENTORY_DB_PATH", "data/app.sqlite3")
    paths = AppPaths(
        project_root=PROJECT_ROOT,
        data_dir=data_dir,
        exports_dir=exports_dir,
        db_path=db_path,
    )
    paths.ensure()
    return paths


DEFAULT_CATEGORY_RE = "网球拍"
DEFAULT_INTERVAL_MINUTES = 60
DEFAULT_PAGE_SIZE = 100
DEFAULT_TIMEOUT = 25
DEFAULT_MAX_RETRIES = 3
DEFAULT_BACKOFF_FACTOR = 1.2
CN_TZ = ZoneInfo("Asia/Shanghai")


def mask_secret(value: str | None, visible: int = 3) -> str:
    if not value:
        return ""
    if len(value) <= visible * 2:
        return "*" * len(value)
    return f"{value[:visible]}***{value[-visible:]}"


SENSITIVE_PATTERNS = [
    re.compile(r"(?i)(ASP\.NET_SessionId=)([^;,\s]+)"),
    re.compile(r"(?i)(acw_tc=)([^;,\s]+)"),
    re.compile(r"(?i)(password[\"'=:\s]+)([^\"'&,\s}]+)"),
    re.compile(r"(?i)(\"password\"\s*:\s*\")([^\"]+)"),
    re.compile(r"(?i)([?&]p=)([^&]+)"),
    re.compile(r"(?i)([?&]sign=)([^&]+)"),
    re.compile(r"(?i)(\"p\"\s*:\s*\")([^\"]+)"),
    re.compile(r"(?i)(\"sign\"\s*:\s*\")([^\"]+)"),
]


def sanitize_text(value: str | None, limit: int = 300) -> str:
    if not value:
        return ""
    sanitized = str(value)
    for pattern in SENSITIVE_PATTERNS:
        sanitized = pattern.sub(lambda match: f"{match.group(1)}***", sanitized)
    return sanitized[:limit]


def format_percent(value: object) -> str:
    if value is None or value == "":
        return "-"
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return "-"
    return f"{number:.2f}%"


def format_cn_datetime(value: object) -> str:
    if value is None:
        return "-"
    if isinstance(value, str):
        normalized = value.strip()
        if not normalized:
            return "-"
        if normalized.endswith("Z"):
            normalized = normalized[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(normalized)
        except ValueError:
            return "-"
    elif isinstance(value, datetime):
        dt = value
    else:
        return "-"

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=CN_TZ)
    else:
        dt = dt.astimezone(CN_TZ)
    return dt.strftime("%Y-%m-%d %H:%M:%S")
