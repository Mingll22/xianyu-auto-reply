from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path
from typing import Iterable

from openpyxl import Workbook
from openpyxl.utils import get_column_letter

from inventory_reverse.config import format_cn_datetime, format_percent
from inventory_reverse.parsers import FIELD_LABELS


EXPORT_COLUMNS: list[tuple[str, str]] = [
    ("usercode", "商品编号"),
    ("fullname", "商品名称"),
    ("matched_category_path", "分类"),
    ("unit1", "单位"),
    ("qty", "数量"),
    ("preprice", FIELD_LABELS["preprice"]),
    ("preprice2", FIELD_LABELS["preprice2"]),
    ("preprice4", FIELD_LABELS["preprice4"]),
    ("costprice", "成本"),
    ("grossprofit", "毛利率"),
    ("updated_at", "本地更新时间"),
    ("first_seen_at", "首次采集"),
    ("last_seen_at", "最近看到"),
    ("source_modifiedtime_iso", "业务修改时间"),
]

DATETIME_FIELDS = {"updated_at", "first_seen_at", "last_seen_at", "source_modifiedtime_iso", "modifiedtime_iso", "collected_at"}
PERCENT_FIELDS = {"grossprofit"}
LIST_JOIN_FIELDS = {"matched_category_text", "matched_category_path", "matched_category_typeids"}


def make_export_path(directory: Path, suffix: str) -> Path:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return directory / f"products_{timestamp}.{suffix}"


def export_products_csv(records: Iterable[dict], output_path: Path) -> Path:
    rows = [_export_row(row) for row in records]
    with output_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=[label for _, label in EXPORT_COLUMNS])
        writer.writeheader()
        writer.writerows(rows)
    return output_path


def export_products_xlsx(records: Iterable[dict], output_path: Path) -> Path:
    rows = [_export_row(row) for row in records]
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "products"
    sheet.freeze_panes = "A2"
    headers = [label for _, label in EXPORT_COLUMNS]
    sheet.append(headers)

    for row in rows:
        sheet.append([row[label] for label in headers])

    for index, label in enumerate(headers, start=1):
        samples = [len(str(row.get(label, ""))) for row in rows[:100]]
        width = max([len(label), *samples, 0])
        sheet.column_dimensions[get_column_letter(index)].width = min(width + 2, 40)

    workbook.save(output_path)
    return output_path


def _export_row(row: dict) -> dict[str, object]:
    return {label: _export_value(field, row.get(field, "")) for field, label in EXPORT_COLUMNS}


def _export_value(field: str, value: object) -> object:
    if field in DATETIME_FIELDS:
        return format_cn_datetime(value)
    if field in PERCENT_FIELDS:
        return format_percent(value)
    if field == "matched_category_path":
        return _display_category_paths(value)
    if field in LIST_JOIN_FIELDS:
        return _join_values(value)
    if field == "unit1":
        return value or "-"
    if value is None or value == "":
        return "-"
    return value


def _display_category_paths(value: object) -> str:
    values = _as_list(value)
    if not values:
        return "-"
    normalized = []
    for item in values:
        text = str(item or "").strip()
        if text.startswith("全部分类 / "):
            text = text[len("全部分类 / "):].strip() or "全部商品"
        elif text == "全部分类":
            text = "全部商品"
        normalized.append(text or "-")
    return "；".join(normalized)


def _join_values(value: object) -> str:
    values = _as_list(value)
    if not values:
        return "-"
    return "；".join(str(item) for item in values if str(item or "").strip()) or "-"


def _as_list(value: object) -> list[object]:
    if isinstance(value, list):
        return value
    if value is None or value == "":
        return []
    return [value]
