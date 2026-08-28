from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, Iterator

from inventory_reverse.config import DEFAULT_CATEGORY_RE, DEFAULT_INTERVAL_MINUTES, mask_secret, sanitize_text
from inventory_reverse.parsers import FIELD_LABELS, normalize_field_label
from inventory_reverse.schemas import (
    CategoryNode,
    category_tree_node_id,
    is_category_tree_root_parent,
)


NOW_SQL = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"
RUN_STATUSES = {"queued", "running", "success", "partial_success", "failed"}
RUN_STAGES = {
    "queued",
    "login",
    "category_fetch",
    "category_parse",
    "matching_nodes",
    "collecting_node",
    "collecting_page",
    "saving_products",
    "success",
    "partial_success",
    "failed",
}
SETTINGS_KEYS = {
    "company_name",
    "username_plain",
    "password_plain",
    "category_re",
    "interval_minutes",
    "last_collect_at",
    "last_login_status",
    "last_login_at",
    "last_login_error",
    "masked_session_id",
    "price_column_mapping_json",
    "primary_price_field",
    "primary_price_label",
    "has_explicit_wholesale_price",
    "price_field_note",
}

_SEARCH_TOKEN_RE = re.compile(r"[0-9a-z\u4e00-\u9fff]+")


def normalize_product_search_text(value: object) -> str:
    """Build one punctuation-insensitive catalog identity string."""
    normalized = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return " ".join(_SEARCH_TOKEN_RE.findall(normalized))


def product_search_tokens(value: object) -> tuple[str, ...]:
    """Return bounded, stable tokens while preserving the buyer's order."""
    tokens = tuple(dict.fromkeys(normalize_product_search_text(value).split()))[:12]
    if len(tokens) > 1:
        tokens = tuple(token for token in tokens if len(token) > 1)
    return tokens


def product_search_score(fullname: object, name: object, usercode: object, query: object) -> int:
    """Rank exact/complete matches first, then vote once per matched token.

    Punctuation and whitespace are ignored for identity matching.  A query does
    not require every token to exist: partial candidates stay visible but sort
    below complete matches, which is important for short multi-turn buyer input.
    """
    normalized_query = normalize_product_search_text(query)
    tokens = product_search_tokens(query)
    if not normalized_query or not tokens:
        return 0

    title = normalize_product_search_text(fullname)
    short_name = normalize_product_search_text(name)
    sku = normalize_product_search_text(usercode)
    query_compact = normalized_query.replace(" ", "")
    title_compact = title.replace(" ", "")
    name_compact = short_name.replace(" ", "")
    sku_compact = sku.replace(" ", "")

    score = 0
    if query_compact and query_compact == sku_compact:
        score += 3000
    if normalized_query and normalized_query in title:
        score += 2400
    elif len(query_compact) >= 3 and query_compact in title_compact:
        score += 2100
    if normalized_query and normalized_query in short_name:
        score += 1600
    elif len(query_compact) >= 3 and query_compact in name_compact:
        score += 1400
    if normalized_query and normalized_query in sku:
        score += 1800
    elif len(query_compact) >= 3 and query_compact in sku_compact:
        score += 1600

    matched_tokens = 0
    for token in tokens:
        token_score = 0
        if token in title or token in title_compact:
            token_score = max(token_score, 120)
        if token in short_name or token in name_compact:
            token_score = max(token_score, 90)
        if token in sku or token in sku_compact:
            token_score = max(token_score, 150)
        if token_score:
            matched_tokens += 1
            score += token_score

    minimum_token_matches = max(1, (len(tokens) + 1) // 2)
    if matched_tokens < minimum_token_matches:
        return 0

    # Coverage is deliberately stronger than one isolated token vote, so
    # ``Head Boom 98s`` ranks Head Boom rows ahead of unrelated 98s rows even
    # when no catalog title contains all three terms.
    score += round(900 * matched_tokens / len(tokens)) if matched_tokens else 0
    if matched_tokens == len(tokens):
        score += 1200
    return score


def utc_now_iso() -> str:
    return datetime.now(tz=UTC).isoformat()


class DatabaseRepository:
    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        connection.create_function("product_search_score", 4, product_search_score, deterministic=True)
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        yield connection
        connection.close()

    def init_db(self) -> None:
        with self.connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT,
                    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
                );

                CREATE TABLE IF NOT EXISTS category_nodes (
                    node_key TEXT PRIMARY KEY,
                    node_id TEXT,
                    parent_node_id TEXT,
                    text TEXT NOT NULL,
                    data_id TEXT,
                    typeid TEXT,
                    partypeid TEXT,
                    parid TEXT,
                    level TEXT,
                    leveal TEXT,
                    isclass INTEGER,
                    sonnum INTEGER,
                    direct_product_count INTEGER NOT NULL DEFAULT 0,
                    subtree_product_count INTEGER NOT NULL DEFAULT 0,
                    raw_json TEXT,
                    fullname TEXT,
                    path TEXT,
                    page_id TEXT,
                    collected_at TEXT NOT NULL,
                    last_seen_at TEXT
                );

                CREATE TABLE IF NOT EXISTS products (
                    product_key TEXT PRIMARY KEY,
                    id TEXT,
                    typeid TEXT,
                    ucode TEXT,
                    usercode TEXT,
                    fullname TEXT,
                    name TEXT,
                    pname TEXT,
                    namepy TEXT,
                    standard TEXT,
                    type TEXT,
                    area TEXT,
                    brandname TEXT,
                    ptypeunit TEXT,
                    unit1 TEXT,
                    barcode TEXT,
                    fullbarcode TEXT,
                    preprice REAL,
                    preprice2 REAL,
                    preprice3 REAL,
                    preprice4 REAL,
                    preprice5 REAL,
                    preprice6 REAL,
                    preprice_6 REAL,
                    preprice_7 REAL,
                    preprice_8 REAL,
                    preprice_9 REAL,
                    preprice_10 REAL,
                    minprice REAL,
                    recprice REAL,
                    recpricebase REAL,
                    costprice REAL,
                    dprecprice REAL,
                    grossprofit REAL,
                    retailprice REAL,
                    qty REAL,
                    qtyshow REAL,
                    lockqty REAL,
                    surpqty REAL,
                    saleqty REAL,
                    urate REAL,
                    pic_url TEXT,
                    isstop INTEGER,
                    isclass INTEGER,
                    sonnum INTEGER,
                    parid TEXT,
                    partypeid TEXT,
                    leveal TEXT,
                    comment TEXT,
                    ptypecomment TEXT,
                    modifiedtime_ms INTEGER,
                    modifiedtime_iso TEXT,
                    source_modifiedtime_ms INTEGER,
                    source_modifiedtime_iso TEXT,
                    raw_json TEXT NOT NULL,
                    raw_hash TEXT,
                    matched_category_text TEXT NOT NULL,
                    matched_category_path TEXT NOT NULL,
                    matched_category_typeids TEXT NOT NULL DEFAULT '[]',
                    collected_at TEXT NOT NULL,
                    first_seen_at TEXT,
                    last_seen_at TEXT,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
                );

                CREATE TABLE IF NOT EXISTS collect_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trigger_source TEXT NOT NULL,
                    status TEXT NOT NULL,
                    stage TEXT NOT NULL DEFAULT 'queued',
                    category_re TEXT NOT NULL,
                    page_size INTEGER NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    duration_seconds REAL,
                    matched_node_count INTEGER NOT NULL DEFAULT 0,
                    completed_node_count INTEGER NOT NULL DEFAULT 0,
                    current_node_text TEXT,
                    current_node_index INTEGER NOT NULL DEFAULT 0,
                    current_node_product_count INTEGER NOT NULL DEFAULT 0,
                    requested_page_count INTEGER NOT NULL DEFAULT 0,
                    success_page_count INTEGER NOT NULL DEFAULT 0,
                    failed_page_count INTEGER NOT NULL DEFAULT 0,
                    inserted_count INTEGER NOT NULL DEFAULT 0,
                    updated_count INTEGER NOT NULL DEFAULT 0,
                    unchanged_count INTEGER NOT NULL DEFAULT 0,
                    seen_count INTEGER NOT NULL DEFAULT 0,
                    total_product_count INTEGER NOT NULL DEFAULT 0,
                    error_message TEXT,
                    last_progress_at TEXT
                );

                CREATE TABLE IF NOT EXISTS collect_run_nodes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER NOT NULL,
                    node_key TEXT NOT NULL,
                    text TEXT NOT NULL,
                    path TEXT NOT NULL,
                    data_id TEXT,
                    typeid TEXT,
                    page_id TEXT,
                    status TEXT NOT NULL DEFAULT 'queued',
                    started_at TEXT,
                    finished_at TEXT,
                    page_count INTEGER NOT NULL DEFAULT 0,
                    success_page_count INTEGER NOT NULL DEFAULT 0,
                    failed_page_count INTEGER NOT NULL DEFAULT 0,
                    product_count INTEGER NOT NULL DEFAULT 0,
                    error_message TEXT,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                    FOREIGN KEY(run_id) REFERENCES collect_runs(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS collect_run_pages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER NOT NULL,
                    node_key TEXT NOT NULL,
                    node_text TEXT,
                    node_data_id TEXT,
                    first_offset INTEGER NOT NULL,
                    page_size INTEGER NOT NULL,
                    count INTEGER,
                    status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    http_status INTEGER,
                    item_count INTEGER,
                    returned_count INTEGER,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    error_message TEXT,
                    started_at TEXT,
                    finished_at TEXT,
                    duration_seconds REAL,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                    FOREIGN KEY(run_id) REFERENCES collect_runs(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS request_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER,
                    phase TEXT,
                    method TEXT NOT NULL,
                    url TEXT NOT NULL,
                    status_code INTEGER,
                    success INTEGER NOT NULL,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    duration_ms INTEGER,
                    error_summary TEXT,
                    response_preview TEXT,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                    FOREIGN KEY(run_id) REFERENCES collect_runs(id) ON DELETE SET NULL
                );
                """
            )
            self._ensure_columns(connection)
            self._ensure_default_settings(connection)
            self._backfill_product_metadata(connection)
            self._backfill_category_metadata(connection)
            connection.commit()

    def _ensure_columns(self, connection: sqlite3.Connection) -> None:
        self._ensure_table_columns(
            connection,
            "category_nodes",
            {
                "node_id": "TEXT",
                "parent_node_id": "TEXT",
                "level": "TEXT",
                "leveal": "TEXT",
                "isclass": "INTEGER",
                "sonnum": "INTEGER",
                "direct_product_count": "INTEGER NOT NULL DEFAULT 0",
                "subtree_product_count": "INTEGER NOT NULL DEFAULT 0",
                "raw_json": "TEXT",
                "last_seen_at": "TEXT",
            },
        )
        self._ensure_table_columns(
            connection,
            "products",
            {
                "ucode": "TEXT",
                "pname": "TEXT",
                "barcode": "TEXT",
                "fullbarcode": "TEXT",
                "preprice": "REAL",
                "preprice2": "REAL",
                "preprice3": "REAL",
                "preprice4": "REAL",
                "preprice5": "REAL",
                "preprice6": "REAL",
                "preprice_6": "REAL",
                "preprice_7": "REAL",
                "preprice_8": "REAL",
                "preprice_9": "REAL",
                "preprice_10": "REAL",
                "minprice": "REAL",
                "recpricebase": "REAL",
                "costprice": "REAL",
                "dprecprice": "REAL",
                "grossprofit": "REAL",
                "urate": "REAL",
                "ptypecomment": "TEXT",
                "pic_url": "TEXT",
                "isstop": "INTEGER",
                "isclass": "INTEGER",
                "sonnum": "INTEGER",
                "matched_category_typeids": "TEXT NOT NULL DEFAULT '[]'",
                "source_modifiedtime_ms": "INTEGER",
                "source_modifiedtime_iso": "TEXT",
                "raw_hash": "TEXT",
                "first_seen_at": "TEXT",
                "last_seen_at": "TEXT",
            },
        )
        self._ensure_table_columns(
            connection,
            "collect_runs",
            {
                "stage": "TEXT NOT NULL DEFAULT 'queued'",
                "completed_node_count": "INTEGER NOT NULL DEFAULT 0",
                "current_node_text": "TEXT",
                "current_node_index": "INTEGER NOT NULL DEFAULT 0",
                "current_node_product_count": "INTEGER NOT NULL DEFAULT 0",
                "last_progress_at": "TEXT",
                "unchanged_count": "INTEGER NOT NULL DEFAULT 0",
                "seen_count": "INTEGER NOT NULL DEFAULT 0",
            },
        )
        self._ensure_table_columns(
            connection,
            "collect_run_nodes",
            {
                "started_at": "TEXT",
                "finished_at": "TEXT",
                "page_count": "INTEGER NOT NULL DEFAULT 0",
                "success_page_count": "INTEGER NOT NULL DEFAULT 0",
                "failed_page_count": "INTEGER NOT NULL DEFAULT 0",
                "product_count": "INTEGER NOT NULL DEFAULT 0",
                "error_message": "TEXT",
            },
        )
        self._ensure_table_columns(
            connection,
            "collect_run_pages",
            {
                "node_text": "TEXT",
                "node_data_id": "TEXT",
                "count": "INTEGER",
                "attempts": "INTEGER NOT NULL DEFAULT 0",
                "http_status": "INTEGER",
                "started_at": "TEXT",
                "finished_at": "TEXT",
                "duration_seconds": "REAL",
            },
        )
        self._ensure_table_columns(
            connection,
            "request_logs",
            {
                "phase": "TEXT",
                "response_preview": "TEXT",
            },
        )

    def _ensure_table_columns(
        self,
        connection: sqlite3.Connection,
        table_name: str,
        columns: dict[str, str],
    ) -> None:
        existing = {
            row["name"]
            for row in connection.execute(f"PRAGMA table_info({table_name})").fetchall()
        }
        for column_name, definition in columns.items():
            if column_name not in existing:
                connection.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {definition}")

    def _ensure_default_settings(self, connection: sqlite3.Connection) -> None:
        defaults = {
            "company_name": "",
            "username_plain": "",
            "password_plain": "",
            "category_re": DEFAULT_CATEGORY_RE,
            "interval_minutes": str(DEFAULT_INTERVAL_MINUTES),
            "last_collect_at": "",
            "last_login_status": "",
            "last_login_at": "",
            "last_login_error": "",
            "masked_session_id": "",
            "price_column_mapping_json": "{}",
            "primary_price_field": "preprice",
            "primary_price_label": "批发价格",
            "has_explicit_wholesale_price": "1",
            "price_field_note": "字段中文优先来自 CustomFieldsScript.gspx；主价格列默认展示“批发价格”。",
        }
        for key, value in defaults.items():
            connection.execute(
                """
                INSERT INTO settings(key, value)
                VALUES(?, ?)
                ON CONFLICT(key) DO NOTHING
                """,
                (key, value),
            )

    def _backfill_product_metadata(self, connection: sqlite3.Connection) -> None:
        rows = connection.execute(
            """
            SELECT *
            FROM products
            """
        ).fetchall()
        for row in rows:
            product = dict(row)
            normalized_paths = _normalize_json_paths(product.get("matched_category_path"))
            source_modifiedtime_ms = product.get("source_modifiedtime_ms") or product.get("modifiedtime_ms")
            source_modifiedtime_iso = product.get("source_modifiedtime_iso") or product.get("modifiedtime_iso")
            first_seen_at = (
                product.get("first_seen_at")
                or product.get("created_at")
                or product.get("collected_at")
                or product.get("updated_at")
                or utc_now_iso()
            )
            last_seen_at = (
                product.get("last_seen_at")
                or product.get("collected_at")
                or product.get("updated_at")
                or first_seen_at
            )
            raw_hash = product.get("raw_hash") or _build_product_raw_hash(
                {
                    **product,
                    "matched_category_text": _json_list(product.get("matched_category_text")),
                    "matched_category_path": normalized_paths,
                    "matched_category_typeids": _json_list(product.get("matched_category_typeids")),
                    "source_modifiedtime_ms": source_modifiedtime_ms,
                    "source_modifiedtime_iso": source_modifiedtime_iso,
                }
            )
            connection.execute(
                """
                UPDATE products
                SET matched_category_path=?,
                    source_modifiedtime_ms=?,
                    source_modifiedtime_iso=?,
                    first_seen_at=?,
                    last_seen_at=?,
                    raw_hash=?
                WHERE product_key=?
                """,
                (
                    json.dumps(normalized_paths, ensure_ascii=False),
                    source_modifiedtime_ms,
                    source_modifiedtime_iso,
                    first_seen_at,
                    last_seen_at,
                    raw_hash,
                    product["product_key"],
                ),
            )

    def _backfill_category_metadata(self, connection: sqlite3.Connection) -> None:
        rows = connection.execute(
            """
            SELECT *
            FROM category_nodes
            """
        ).fetchall()
        for row in rows:
            category = dict(row)
            source_node_id = str(category.get("data_id") or category.get("node_key") or "")
            source_parent_node_id = str(category.get("parid") or "")
            node_id = category_tree_node_id(source_node_id, category.get("node_key"))
            parent_node_id = (
                ""
                if source_parent_node_id in {"", "0"}
                else category_tree_node_id(source_parent_node_id)
            )
            level = str(category.get("level") or category.get("leveal") or "")
            raw_json = category.get("raw_json") or json.dumps(
                {
                    "_text": category.get("text") or "",
                    "_data": {
                        "id": source_node_id,
                        "typeid": category.get("typeid") or "",
                        "partypeid": category.get("partypeid") or "",
                        "parid": source_parent_node_id,
                        "fullname": category.get("fullname") or category.get("text") or "",
                        "leveal": level,
                        "isclass": category.get("isclass"),
                        "sonnum": category.get("sonnum"),
                    },
                },
                ensure_ascii=False,
                sort_keys=True,
            )
            last_seen_at = category.get("last_seen_at") or category.get("collected_at") or utc_now_iso()
            connection.execute(
                """
                UPDATE category_nodes
                SET node_id=?,
                    parent_node_id=?,
                    level=?,
                    raw_json=?,
                    last_seen_at=?
                WHERE node_key=?
                """,
                (node_id, parent_node_id, level, raw_json, last_seen_at, category["node_key"]),
            )

    def get_settings(self) -> dict[str, Any]:
        with self.connect() as connection:
            rows = connection.execute("SELECT key, value FROM settings").fetchall()
        settings = {row["key"]: row["value"] for row in rows}
        settings.setdefault("category_re", DEFAULT_CATEGORY_RE)
        settings.setdefault("interval_minutes", str(DEFAULT_INTERVAL_MINUTES))
        settings["interval_minutes"] = int(settings.get("interval_minutes") or DEFAULT_INTERVAL_MINUTES)
        return settings

    def save_settings(self, values: dict[str, Any]) -> None:
        existing = self.get_settings()
        payload = dict(existing)
        payload.update({key: value for key, value in values.items() if key in SETTINGS_KEYS})
        if "password_plain" in values and not values["password_plain"]:
            payload["password_plain"] = existing.get("password_plain", "")

        with self.connect() as connection:
            for key, value in payload.items():
                connection.execute(
                    """
                    INSERT INTO settings(key, value, updated_at)
                    VALUES(?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                    """,
                    (key, "" if value is None else str(value), utc_now_iso()),
                )
            connection.commit()

    def is_configured(self) -> bool:
        settings = self.get_settings()
        return bool(
            str(settings.get("company_name", "")).strip()
            and str(settings.get("username_plain", "")).strip()
            and str(settings.get("password_plain", "")).strip()
        )

    def create_run(self, trigger_source: str, category_re: str, page_size: int) -> int:
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO collect_runs(trigger_source, status, stage, category_re, page_size, started_at, last_progress_at)
                VALUES(?, 'running', 'queued', ?, ?, ?, ?)
                """,
                (trigger_source, category_re, page_size, utc_now_iso(), utc_now_iso()),
            )
            connection.commit()
            return int(cursor.lastrowid)

    def update_run(self, run_id: int, **fields: Any) -> None:
        if not fields:
            return
        if "stage" in fields and fields["stage"] not in RUN_STAGES:
            raise ValueError(f"非法 run 阶段: {fields['stage']}")
        fields.setdefault("last_progress_at", utc_now_iso())
        assignments = ", ".join(f"{key}=?" for key in fields)
        values = list(fields.values()) + [run_id]
        with self.connect() as connection:
            connection.execute(f"UPDATE collect_runs SET {assignments} WHERE id=?", values)
            connection.commit()

    def finalize_run(self, run_id: int, status: str, **fields: Any) -> None:
        if status not in RUN_STATUSES:
            raise ValueError(f"非法 run 状态: {status}")
        finished_at = utc_now_iso()
        run = self.get_run(run_id) or {}
        started_at = run.get("started_at")
        duration = None
        if started_at:
            duration = max(
                0.0,
                (datetime.fromisoformat(finished_at) - datetime.fromisoformat(started_at)).total_seconds(),
            )
        payload = {
            "status": status,
            "stage": status,
            "finished_at": finished_at,
            "duration_seconds": duration,
            **fields,
        }
        self.update_run(run_id, **payload)
        if status in {"success", "partial_success"}:
            self.save_settings({"last_collect_at": finished_at})

    def has_running_run(self) -> bool:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM collect_runs WHERE status='running' LIMIT 1"
            ).fetchone()
        return row is not None

    def insert_run_node(self, run_id: int, node: CategoryNode, status: str = "pending") -> int:
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO collect_run_nodes(run_id, node_key, text, path, data_id, typeid, page_id, status)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (run_id, node.node_key, node.text, node.path, node.data_id, node.typeid, node.page_id, status),
            )
            connection.commit()
            return int(cursor.lastrowid)

    def update_run_node(self, run_id: int, node_key: str, **fields: Any) -> None:
        if not fields:
            return
        assignments = ", ".join(f"{key}=?" for key in fields)
        values = list(fields.values()) + [run_id, node_key]
        with self.connect() as connection:
            connection.execute(
                f"UPDATE collect_run_nodes SET {assignments} WHERE run_id=? AND node_key=?",
                values,
            )
            connection.commit()

    def upsert_category_nodes(self, nodes: list[CategoryNode]) -> None:
        now = utc_now_iso()
        with self.connect() as connection:
            connection.executemany(
                """
                INSERT INTO category_nodes(
                    node_key, node_id, parent_node_id, text, data_id, typeid, partypeid, parid, level, leveal,
                    isclass, sonnum, raw_json, fullname, path, page_id, collected_at, last_seen_at
                )
                VALUES(
                    :node_key, :node_id, :parent_node_id, :text, :data_id, :typeid, :partypeid, :parid, :level, :leveal,
                    :isclass, :sonnum, :raw_json, :fullname, :path, :page_id, :collected_at, :last_seen_at
                )
                ON CONFLICT(node_key) DO UPDATE SET
                    node_id=excluded.node_id,
                    parent_node_id=excluded.parent_node_id,
                    text=excluded.text,
                    data_id=excluded.data_id,
                    typeid=excluded.typeid,
                    partypeid=excluded.partypeid,
                    parid=excluded.parid,
                    level=excluded.level,
                    leveal=excluded.leveal,
                    isclass=excluded.isclass,
                    sonnum=excluded.sonnum,
                    raw_json=excluded.raw_json,
                    fullname=excluded.fullname,
                    path=excluded.path,
                    page_id=excluded.page_id,
                    collected_at=excluded.collected_at,
                    last_seen_at=excluded.last_seen_at
                """,
                [
                    {
                        "node_key": node.node_key,
                        "node_id": node.node_id,
                        "parent_node_id": node.parent_node_id,
                        "text": node.text,
                        "data_id": node.data_id,
                        "typeid": node.typeid,
                        "partypeid": node.partypeid,
                        "parid": node.parid,
                        "level": node.leveal,
                        "leveal": node.leveal,
                        "isclass": _bool_to_int(node.isclass),
                        "sonnum": node.sonnum,
                        "raw_json": node.raw_json_compact,
                        "fullname": node.fullname,
                        "path": node.path,
                        "page_id": node.page_id,
                        "collected_at": now,
                        "last_seen_at": now,
                    }
                    for node in nodes
                ],
            )
            connection.commit()

    def create_run_page(
        self,
        run_id: int,
        node_key: str,
        node_text: str,
        node_data_id: str,
        first_offset: int,
        page_size: int,
        status: str = "queued",
        attempts: int = 0,
    ) -> int:
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO collect_run_pages(
                    run_id, node_key, node_text, node_data_id, first_offset, page_size, count,
                    status, attempts, started_at
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    node_key,
                    node_text,
                    node_data_id,
                    first_offset,
                    page_size,
                    page_size,
                    status,
                    attempts,
                    utc_now_iso(),
                ),
            )
            connection.commit()
            return int(cursor.lastrowid)

    def update_run_page(self, page_id: int, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = utc_now_iso()
        assignments = ", ".join(f"{key}=?" for key in fields)
        values = list(fields.values()) + [page_id]
        with self.connect() as connection:
            connection.execute(f"UPDATE collect_run_pages SET {assignments} WHERE id=?", values)
            connection.commit()

    def log_request(
        self,
        method: str,
        url: str,
        success: bool,
        retry_count: int,
        phase: str | None = None,
        status_code: int | None = None,
        duration_ms: int | None = None,
        error_summary: str | None = None,
        response_preview: str | None = None,
        run_id: int | None = None,
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO request_logs(
                    run_id, phase, method, url, status_code, success, retry_count, duration_ms, error_summary, response_preview
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    phase,
                    method.upper(),
                    url,
                    status_code,
                    1 if success else 0,
                    retry_count,
                    duration_ms,
                    sanitize_text(error_summary, limit=500),
                    sanitize_text(response_preview, limit=300),
                ),
            )
            connection.commit()

    def upsert_products(self, products: list[dict[str, Any]]) -> dict[str, int]:
        inserted = 0
        updated = 0
        unchanged = 0
        seen = 0
        now = utc_now_iso()
        with self.connect() as connection:
            for product in products:
                seen += 1
                payload = dict(product)
                for key, default in {
                    "matched_category_text": [],
                    "matched_category_path": [],
                    "matched_category_typeids": [],
                }.items():
                    payload.setdefault(key, default)
                existing = connection.execute(
                    """
                    SELECT product_key, matched_category_text, matched_category_path, matched_category_typeids,
                           raw_hash, first_seen_at, updated_at
                    FROM products
                    WHERE product_key=?
                    """,
                    (payload["product_key"],),
                ).fetchone()
                if existing:
                    inserted_flag = False
                    merged_texts = _merge_json_list(existing["matched_category_text"], payload["matched_category_text"])
                    merged_paths = _merge_json_list(
                        existing["matched_category_path"],
                        payload["matched_category_path"],
                        normalizer=normalize_category_path,
                    )
                    merged_typeids = _merge_json_list(
                        existing["matched_category_typeids"],
                        payload["matched_category_typeids"],
                    )
                else:
                    inserted_flag = True
                    merged_texts = _json_list(payload["matched_category_text"])
                    merged_paths = _normalize_json_paths(payload["matched_category_path"])
                    merged_typeids = _json_list(payload["matched_category_typeids"])

                for key, default in {
                    "id": "",
                    "typeid": "",
                    "ucode": None,
                    "usercode": "",
                    "fullname": "",
                    "name": "",
                    "pname": "",
                    "namepy": "",
                    "standard": "",
                    "type": "",
                    "area": "",
                    "brandname": "",
                    "ptypeunit": "",
                    "unit1": "",
                    "barcode": "",
                    "fullbarcode": "",
                    "preprice": None,
                    "preprice2": None,
                    "preprice3": None,
                    "preprice4": None,
                    "preprice5": None,
                    "preprice6": None,
                    "preprice_6": None,
                    "preprice_7": None,
                    "preprice_8": None,
                    "preprice_9": None,
                    "preprice_10": None,
                    "minprice": None,
                    "recprice": None,
                    "recpricebase": None,
                    "costprice": None,
                    "dprecprice": None,
                    "grossprofit": None,
                    "retailprice": None,
                    "qty": None,
                    "qtyshow": None,
                    "lockqty": None,
                    "surpqty": None,
                    "saleqty": None,
                    "urate": None,
                    "pic_url": "",
                    "isstop": None,
                    "isclass": None,
                    "sonnum": None,
                    "parid": "",
                    "partypeid": "",
                    "leveal": "",
                    "comment": "",
                    "ptypecomment": "",
                    "modifiedtime_ms": None,
                    "modifiedtime_iso": None,
                    "source_modifiedtime_ms": None,
                    "source_modifiedtime_iso": None,
                    "raw_json": "{}",
                    "matched_category_typeids": "[]",
                    "raw_hash": "",
                }.items():
                    payload.setdefault(key, default)
                payload["source_modifiedtime_ms"] = payload.get("source_modifiedtime_ms") or payload.get("modifiedtime_ms")
                payload["source_modifiedtime_iso"] = payload.get("source_modifiedtime_iso") or payload.get("modifiedtime_iso")
                payload["modifiedtime_ms"] = payload.get("modifiedtime_ms") or payload.get("source_modifiedtime_ms")
                payload["modifiedtime_iso"] = payload.get("modifiedtime_iso") or payload.get("source_modifiedtime_iso")
                payload["matched_category_text"] = json.dumps(merged_texts, ensure_ascii=False)
                payload["matched_category_path"] = json.dumps(merged_paths, ensure_ascii=False)
                payload["matched_category_typeids"] = json.dumps(merged_typeids, ensure_ascii=False)
                payload["collected_at"] = payload.get("collected_at") or now
                payload["first_seen_at"] = (
                    existing["first_seen_at"] if existing and existing["first_seen_at"] else payload.get("first_seen_at") or now
                )
                payload["last_seen_at"] = now
                payload["raw_hash"] = _build_product_raw_hash(
                    {
                        **payload,
                        "matched_category_text": merged_texts,
                        "matched_category_path": merged_paths,
                        "matched_category_typeids": merged_typeids,
                    }
                )
                business_changed = inserted_flag or payload["raw_hash"] != (existing["raw_hash"] if existing else None)
                payload["updated_at"] = now if business_changed else (existing["updated_at"] if existing else now)

                connection.execute(
                    """
                    INSERT INTO products(
                        product_key, id, typeid, ucode, usercode, fullname, name, pname, namepy, standard, type,
                        area, brandname, ptypeunit, unit1, barcode, fullbarcode, preprice, preprice2,
                        preprice3, preprice4, preprice5, preprice6, preprice_6, preprice_7, preprice_8,
                        preprice_9, preprice_10, minprice, recprice, recpricebase, costprice, dprecprice,
                        grossprofit, retailprice, qty, qtyshow, lockqty, surpqty, saleqty, urate, pic_url,
                        isstop, isclass, sonnum, parid, partypeid, leveal, comment, ptypecomment,
                        modifiedtime_ms, modifiedtime_iso, source_modifiedtime_ms, source_modifiedtime_iso,
                        raw_json, raw_hash, matched_category_text, matched_category_path,
                        matched_category_typeids, collected_at, first_seen_at, last_seen_at, updated_at
                    )
                    VALUES(
                        :product_key, :id, :typeid, :ucode, :usercode, :fullname, :name, :pname, :namepy, :standard, :type,
                        :area, :brandname, :ptypeunit, :unit1, :barcode, :fullbarcode, :preprice, :preprice2,
                        :preprice3, :preprice4, :preprice5, :preprice6, :preprice_6, :preprice_7, :preprice_8,
                        :preprice_9, :preprice_10, :minprice, :recprice, :recpricebase, :costprice, :dprecprice,
                        :grossprofit, :retailprice, :qty, :qtyshow, :lockqty, :surpqty, :saleqty, :urate, :pic_url,
                        :isstop, :isclass, :sonnum, :parid, :partypeid, :leveal, :comment, :ptypecomment,
                        :modifiedtime_ms, :modifiedtime_iso, :source_modifiedtime_ms, :source_modifiedtime_iso,
                        :raw_json, :raw_hash, :matched_category_text, :matched_category_path,
                        :matched_category_typeids, :collected_at, :first_seen_at, :last_seen_at, :updated_at
                    )
                    ON CONFLICT(product_key) DO UPDATE SET
                        id=excluded.id,
                        typeid=excluded.typeid,
                        ucode=excluded.ucode,
                        usercode=excluded.usercode,
                        fullname=excluded.fullname,
                        name=excluded.name,
                        pname=excluded.pname,
                        namepy=excluded.namepy,
                        standard=excluded.standard,
                        type=excluded.type,
                        area=excluded.area,
                        brandname=excluded.brandname,
                        ptypeunit=excluded.ptypeunit,
                        unit1=excluded.unit1,
                        barcode=excluded.barcode,
                        fullbarcode=excluded.fullbarcode,
                        preprice=excluded.preprice,
                        preprice2=excluded.preprice2,
                        preprice3=excluded.preprice3,
                        preprice4=excluded.preprice4,
                        preprice5=excluded.preprice5,
                        preprice6=excluded.preprice6,
                        preprice_6=excluded.preprice_6,
                        preprice_7=excluded.preprice_7,
                        preprice_8=excluded.preprice_8,
                        preprice_9=excluded.preprice_9,
                        preprice_10=excluded.preprice_10,
                        minprice=excluded.minprice,
                        recprice=excluded.recprice,
                        recpricebase=excluded.recpricebase,
                        costprice=excluded.costprice,
                        dprecprice=excluded.dprecprice,
                        grossprofit=excluded.grossprofit,
                        retailprice=excluded.retailprice,
                        qty=excluded.qty,
                        qtyshow=excluded.qtyshow,
                        lockqty=excluded.lockqty,
                        surpqty=excluded.surpqty,
                        saleqty=excluded.saleqty,
                        urate=excluded.urate,
                        pic_url=excluded.pic_url,
                        isstop=excluded.isstop,
                        isclass=excluded.isclass,
                        sonnum=excluded.sonnum,
                        parid=excluded.parid,
                        partypeid=excluded.partypeid,
                        leveal=excluded.leveal,
                        comment=excluded.comment,
                        ptypecomment=excluded.ptypecomment,
                        modifiedtime_ms=excluded.modifiedtime_ms,
                        modifiedtime_iso=excluded.modifiedtime_iso,
                        source_modifiedtime_ms=excluded.source_modifiedtime_ms,
                        source_modifiedtime_iso=excluded.source_modifiedtime_iso,
                        raw_json=excluded.raw_json,
                        raw_hash=excluded.raw_hash,
                        matched_category_text=excluded.matched_category_text,
                        matched_category_path=excluded.matched_category_path,
                        matched_category_typeids=excluded.matched_category_typeids,
                        collected_at=excluded.collected_at,
                        first_seen_at=excluded.first_seen_at,
                        last_seen_at=excluded.last_seen_at,
                        updated_at=excluded.updated_at
                    """,
                    payload,
                )
                if inserted_flag:
                    inserted += 1
                elif business_changed:
                    updated += 1
                else:
                    unchanged += 1
            connection.commit()
        return {
            "inserted_count": inserted,
            "updated_count": updated,
            "unchanged_count": unchanged,
            "seen_count": seen,
        }

    def list_products(
        self,
        *,
        q: str = "",
        category_re: str = "",
        brand: str = "",
        usercode: str = "",
        fullname: str = "",
        category_typeid: str = "",
        include_children: bool = True,
        limit: int = 50,
        offset: int = 0,
        sort: str = "-updated_at",
        only_in_stock: bool = False,
        only_updated: bool = False,
        updated_after: str = "",
    ) -> tuple[list[dict[str, Any]], int]:
        limit = max(10, min(int(limit or 50), 200))
        offset = max(0, int(offset or 0))
        where_clauses = []
        params: list[Any] = []
        normalized_category_typeid = str(category_typeid or "").strip()

        if q:
            where_clauses.append("product_search_score(fullname, name, usercode, ?) > 0")
            params.append(str(q))
        if category_re:
            like = f"%{category_re}%"
            where_clauses.append("(matched_category_text LIKE ? OR matched_category_path LIKE ?)")
            params.extend([like, like])
        if brand:
            where_clauses.append("brandname LIKE ?")
            params.append(f"%{brand}%")
        if usercode:
            where_clauses.append("usercode LIKE ?")
            params.append(f"%{usercode}%")
        if fullname:
            where_clauses.append("fullname LIKE ?")
            params.append(f"%{fullname}%")
        if normalized_category_typeid and normalized_category_typeid not in {"00000"}:
            typeids = (
                self.category_descendant_typeids(normalized_category_typeid)
                if include_children
                else [normalized_category_typeid]
            )
            type_clauses = []
            for typeid in typeids:
                if include_children:
                    type_clauses.append("(matched_category_typeids LIKE ? OR partypeid=? OR typeid=? OR typeid LIKE ?)")
                    params.extend([f'%"{typeid}"%', typeid, typeid, f"{typeid}%"])
                else:
                    type_clauses.append("(matched_category_typeids LIKE ? OR partypeid=? OR typeid=?)")
                    params.extend([f'%"{typeid}"%', typeid, typeid])
            if type_clauses:
                where_clauses.append(f"({' OR '.join(type_clauses)})")
        if only_in_stock:
            where_clauses.append("COALESCE(qty, 0) > 0")
        if only_updated and updated_after:
            where_clauses.append("updated_at >= ?")
            params.append(updated_after)
        if updated_after:
            if not only_updated:
                where_clauses.append("updated_at >= ?")
                params.append(updated_after)

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        order_sql = self._build_sort_sql(sort)
        ranked_order_sql = (
            f"product_search_score(fullname, name, usercode, ?) DESC, {order_sql}"
            if q
            else order_sql
        )

        with self.connect() as connection:
            total = int(
                connection.execute(
                    f"SELECT COUNT(*) FROM products {where_sql}",
                    params,
                ).fetchone()[0]
            )
            rows = connection.execute(
                f"""
                SELECT * FROM products
                {where_sql}
                ORDER BY {ranked_order_sql}
                LIMIT ? OFFSET ?
                """,
                [*params, *([str(q)] if q else []), limit, offset],
            ).fetchall()

        products = [self._row_to_product(row) for row in rows]
        if only_updated and updated_after:
            for item in products:
                item["is_recently_updated"] = True
        else:
            for item in products:
                item["is_recently_updated"] = bool(updated_after) and str(item.get("updated_at") or "") >= str(updated_after)
        return products, total

    def exportable_products(self, **filters: Any) -> list[dict[str, Any]]:
        collected: list[dict[str, Any]] = []
        limit = 200
        offset = 0
        while True:
            items, total = self.list_products(limit=limit, offset=offset, **filters)
            collected.extend(items)
            offset += limit
            if offset >= total or not items:
                break
        return collected

    def get_product(self, product_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM products
                WHERE product_key=? OR id=?
                LIMIT 1
                """,
                (product_id, product_id),
            ).fetchone()
        return self._row_to_product(row) if row else None

    def list_categories(self) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM category_nodes
                ORDER BY CAST(COALESCE(level, leveal, '0') AS INTEGER), path COLLATE NOCASE, text COLLATE NOCASE
                """
            ).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["node_id"] = str(item.get("node_id") or item.get("data_id") or item.get("node_key") or "")
            persisted_parent_node_id = item.get("parent_node_id")
            item["parent_node_id"] = str(
                item.get("parid") or ""
                if persisted_parent_node_id is None
                else persisted_parent_node_id
            )
            item["level"] = _safe_int(item.get("level") or item.get("leveal"))
            item["direct_product_count"] = _safe_int(item.get("direct_product_count"))
            item["subtree_product_count"] = _safe_int(item.get("subtree_product_count"))
            items.append(item)
        return items

    def category_tree(
        self,
        q: str = "",
        *,
        scope: str = "all",
        category_re: str = "",
    ) -> list[dict[str, Any]]:
        rows = self.list_categories()
        if not rows:
            return []
        nodes_by_tree_id: dict[str, dict[str, Any]] = {}
        roots: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["children"] = []
            item["id"] = str(item.get("data_id") or item["node_id"])
            nodes_by_tree_id[item["node_id"]] = item
        for item in nodes_by_tree_id.values():
            parent_id = str(item.get("parent_node_id") or "")
            parent = nodes_by_tree_id.get(parent_id)
            if parent is None or is_category_tree_root_parent(parent_id):
                roots.append(item)
            else:
                parent["children"].append(item)
        for item in nodes_by_tree_id.values():
            item["children"].sort(key=lambda child: (child.get("level", 0), child.get("text", "")))
        roots.sort(key=lambda child: (child.get("level", 0), child.get("text", "")))
        if scope == "configured" and category_re.strip():
            roots = prune_category_tree_for_pattern(roots, category_re)
        if not q.strip():
            return roots
        pattern = q.strip().lower()
        return [item for item in (_filter_category_branch(root, pattern) for root in roots) if item is not None]

    def get_category(self, category_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM category_nodes
                WHERE node_id=? OR data_id=? OR node_key=? OR typeid=?
                LIMIT 1
                """,
                (category_id, category_id, category_id, category_id),
            ).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["node_id"] = str(item.get("node_id") or item.get("data_id") or item.get("node_key") or "")
        persisted_parent_node_id = item.get("parent_node_id")
        item["parent_node_id"] = str(
            item.get("parid") or ""
            if persisted_parent_node_id is None
            else persisted_parent_node_id
        )
        item["level"] = _safe_int(item.get("level") or item.get("leveal"))
        item["direct_product_count"] = _safe_int(item.get("direct_product_count"))
        item["subtree_product_count"] = _safe_int(item.get("subtree_product_count"))
        return item

    def category_descendant_typeids(self, category_typeid: str) -> list[str]:
        rows = self.list_categories()
        by_typeid = {str(row.get("typeid") or ""): row for row in rows}
        target = by_typeid.get(category_typeid)
        if target is None:
            return [category_typeid]
        by_parent: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            by_parent.setdefault(str(row.get("partypeid") or ""), []).append(row)
        result: list[str] = []
        queue = [target]
        seen: set[str] = set()
        while queue:
            node = queue.pop(0)
            typeid = str(node.get("typeid") or "")
            if not typeid or typeid in seen:
                continue
            seen.add(typeid)
            result.append(typeid)
            queue.extend(by_parent.get(typeid, []))
        return result or [category_typeid]

    def list_runs(self, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM collect_runs
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        return [dict(row) for row in rows]

    def paged_runs(self, limit: int = 50, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
        limit = max(10, min(int(limit or 50), 200))
        offset = max(0, int(offset or 0))
        with self.connect() as connection:
            total = int(connection.execute("SELECT COUNT(*) FROM collect_runs").fetchone()[0])
            rows = connection.execute(
                """
                SELECT * FROM collect_runs
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        return [dict(row) for row in rows], total

    def get_run(self, run_id: int) -> dict[str, Any] | None:
        with self.connect() as connection:
            run = connection.execute(
                "SELECT * FROM collect_runs WHERE id=?",
                (run_id,),
            ).fetchone()
            if run is None:
                return None
            nodes = connection.execute(
                """
                SELECT * FROM collect_run_nodes
                WHERE run_id=?
                ORDER BY id ASC
                """,
                (run_id,),
            ).fetchall()
            pages = connection.execute(
                """
                SELECT * FROM collect_run_pages
                WHERE run_id=?
                ORDER BY node_key, first_offset
                """,
                (run_id,),
            ).fetchall()
        return {
            **dict(run),
            "nodes": [dict(row) for row in nodes],
            "pages": [dict(row) for row in pages],
        }

    def latest_run(self) -> dict[str, Any] | None:
        runs = self.list_runs(limit=1, offset=0)
        return runs[0] if runs else None

    def latest_success_run(self) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM collect_runs
                WHERE status IN ('success', 'partial_success')
                ORDER BY id DESC
                LIMIT 1
                """
            ).fetchone()
        return dict(row) if row else None

    def recent_request_logs(self, limit: int = 100, only_failed: bool = False, offset: int = 0) -> list[dict[str, Any]]:
        limit = max(10, min(int(limit or 100), 200))
        offset = max(0, int(offset or 0))
        where_sql = "WHERE success=0" if only_failed else ""
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM request_logs
                {where_sql}
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """.format(where_sql=where_sql),
                (limit, offset),
            ).fetchall()
        return [dict(row) for row in rows]

    def paged_request_logs(self, limit: int = 100, offset: int = 0, only_failed: bool = False) -> tuple[list[dict[str, Any]], int]:
        limit = max(10, min(int(limit or 100), 200))
        offset = max(0, int(offset or 0))
        where_sql = "WHERE success=0" if only_failed else ""
        with self.connect() as connection:
            total = int(
                connection.execute(
                    f"SELECT COUNT(*) FROM request_logs {where_sql}"
                ).fetchone()[0]
            )
            rows = connection.execute(
                f"""
                SELECT * FROM request_logs
                {where_sql}
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        return [dict(row) for row in rows], total

    def get_request_log(self, log_id: int) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM request_logs WHERE id=? LIMIT 1",
                (log_id,),
            ).fetchone()
        return dict(row) if row else None

    def auth_status(self) -> dict[str, Any]:
        settings = self.get_settings()
        return {
            "last_login_status": settings.get("last_login_status") or None,
            "last_login_at": settings.get("last_login_at") or None,
            "last_login_error": settings.get("last_login_error") or None,
            "masked_session_id": settings.get("masked_session_id") or None,
        }

    def save_auth_status(
        self,
        *,
        success: bool,
        masked_session_id: str = "",
        error_message: str = "",
    ) -> None:
        self.save_settings(
            {
                "last_login_status": "success" if success else "failed",
                "last_login_at": utc_now_iso(),
                "last_login_error": sanitize_text(error_message, limit=500),
                "masked_session_id": masked_session_id,
            }
        )

    def product_count(self) -> int:
        with self.connect() as connection:
            row = connection.execute("SELECT COUNT(*) FROM products").fetchone()
        return int(row[0])

    def request_failures_total(self) -> int:
        with self.connect() as connection:
            row = connection.execute("SELECT COUNT(*) FROM request_logs WHERE success=0").fetchone()
        return int(row[0])

    def safe_settings_summary(self) -> dict[str, Any]:
        settings = self.get_settings()
        return {
            "company_name": settings.get("company_name", ""),
            "username_plain": settings.get("username_plain", ""),
            "password_configured": bool(str(settings.get("password_plain", "")).strip()),
            "category_re": settings.get("category_re", ""),
            "interval_minutes": settings.get("interval_minutes", DEFAULT_INTERVAL_MINUTES),
            "masked_session_id": mask_secret(settings.get("masked_session_id", "")),
            "last_login_status": settings.get("last_login_status", ""),
            "last_login_at": settings.get("last_login_at", ""),
            "last_login_error": settings.get("last_login_error", ""),
        }

    def price_display_config(self) -> dict[str, Any]:
        settings = self.get_settings()
        mapping = self.price_column_mapping()
        normalized_label = normalize_field_label("preprice", settings.get("primary_price_label") or "")
        if not normalized_label or normalized_label in {"预设售价1"}:
            normalized_label = mapping.get("preprice", FIELD_LABELS["preprice"])
        note = str(settings.get("price_field_note") or "").strip()
        if not note or "预设售价1" in note:
            note = "字段中文优先来自 CustomFieldsScript.gspx；主价格列默认展示“批发价格”。"
        return {
            "field": settings.get("primary_price_field") or "preprice",
            "label": normalized_label,
            "has_explicit_wholesale_price": True,
            "note": note,
        }

    def price_column_mapping(self) -> dict[str, str]:
        settings = self.get_settings()
        mapping = dict(FIELD_LABELS)
        raw_mapping = str(settings.get("price_column_mapping_json") or "").strip()
        if not raw_mapping:
            return mapping
        try:
            parsed = json.loads(raw_mapping)
        except json.JSONDecodeError:
            return mapping
        if isinstance(parsed, dict):
            for field_name, label in parsed.items():
                normalized_field = str(field_name or "").strip()
                normalized_label = normalize_field_label(normalized_field, label)
                if normalized_field and normalized_label:
                    mapping[normalized_field] = normalized_label
        for field_name, label in {
            "preprice": FIELD_LABELS["preprice"],
            "preprice2": FIELD_LABELS["preprice2"],
            "preprice4": FIELD_LABELS["preprice4"],
            "preprice5": FIELD_LABELS["preprice5"],
            "preprice6": FIELD_LABELS["preprice6"],
            "preprice_6": FIELD_LABELS["preprice_6"],
            "preprice_7": FIELD_LABELS["preprice_7"],
            "preprice_8": FIELD_LABELS["preprice_8"],
            "preprice_9": FIELD_LABELS["preprice_9"],
            "preprice_10": FIELD_LABELS["preprice_10"],
        }.items():
            if str(mapping.get(field_name) or "").strip() in {"", "预设售价1", "预设售价2", "预设售价4", "预设售价5", "预设售价6", "最近折前进价"}:
                mapping[field_name] = label
        return mapping

    def _build_sort_sql(self, sort: str) -> str:
        direction = "DESC" if sort.startswith("-") else "ASC"
        column = sort[1:] if sort.startswith("-") else sort
        allowed = {
            "fullname": "fullname",
            "qty": "qty",
            "updated_at": "updated_at",
            "modifiedtime_ms": "modifiedtime_ms",
            "source_modifiedtime_ms": "source_modifiedtime_ms",
            "collected_at": "collected_at",
            "brandname": "brandname",
        }
        return f"{allowed.get(column, 'updated_at')} {direction}"

    def _row_to_product(self, row: sqlite3.Row | None) -> dict[str, Any]:
        if row is None:
            return {}
        data = dict(row)
        data["matched_category_text"] = _json_list(data.get("matched_category_text"))
        data["matched_category_path"] = _normalize_json_paths(data.get("matched_category_path"))
        data["matched_category_typeids"] = _json_list(data.get("matched_category_typeids"))
        data["source_modifiedtime_ms"] = data.get("source_modifiedtime_ms") or data.get("modifiedtime_ms")
        data["source_modifiedtime_iso"] = data.get("source_modifiedtime_iso") or data.get("modifiedtime_iso")
        return data

    def recalculate_category_counts(self) -> None:
        categories = self.list_categories()
        if not categories:
            return
        products = self.exportable_products()
        direct_by_typeid: dict[str, set[str]] = {}
        for product in products:
            product_key = str(product.get("product_key") or product.get("id") or "")
            if not product_key:
                continue
            matched_typeids = _json_list(product.get("matched_category_typeids"))
            direct_typeids = matched_typeids
            if not direct_typeids:
                fallback_typeid = str(product.get("partypeid") or product.get("typeid") or "").strip()
                direct_typeids = [fallback_typeid] if fallback_typeid else []
            for typeid in direct_typeids:
                direct_by_typeid.setdefault(typeid, set()).add(product_key)

        by_parent: dict[str, list[dict[str, Any]]] = {}
        for row in categories:
            parent_node_id = str(row.get("parent_node_id") or "")
            if not is_category_tree_root_parent(parent_node_id):
                by_parent.setdefault(parent_node_id, []).append(row)

        descendant_cache: dict[str, set[str]] = {}

        def descendant_typeids(row: dict[str, Any]) -> set[str]:
            node_id = str(row.get("node_id") or row.get("data_id") or row.get("node_key") or "")
            if node_id in descendant_cache:
                return descendant_cache[node_id]
            result: set[str] = set()
            typeid = str(row.get("typeid") or "").strip()
            if typeid:
                result.add(typeid)
            for child in by_parent.get(node_id, []):
                result.update(descendant_typeids(child))
            descendant_cache[node_id] = result
            return result

        with self.connect() as connection:
            for row in categories:
                typeid = str(row.get("typeid") or "").strip()
                direct = len(direct_by_typeid.get(typeid, set()))
                descendants = descendant_typeids(row)
                subtree_keys: set[str] = set()
                for product in products:
                    product_key = str(product.get("product_key") or product.get("id") or "")
                    if not product_key:
                        continue
                    matched_typeids = set(_json_list(product.get("matched_category_typeids")))
                    partypeid = str(product.get("partypeid") or "").strip()
                    product_typeid = str(product.get("typeid") or "").strip()
                    if matched_typeids.intersection(descendants):
                        subtree_keys.add(product_key)
                        continue
                    if partypeid and partypeid in descendants:
                        subtree_keys.add(product_key)
                        continue
                    if product_typeid and any(product_typeid.startswith(candidate) for candidate in descendants if candidate):
                        subtree_keys.add(product_key)
                subtree = len(subtree_keys)
                connection.execute(
                    """
                    UPDATE category_nodes
                    SET direct_product_count=?, subtree_product_count=?
                    WHERE node_key=?
                    """,
                    (direct, subtree, row["node_key"]),
                )
            connection.commit()


def _json_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if str(item)]
    if not value:
        return []
    try:
        parsed = json.loads(str(value))
        if isinstance(parsed, list):
            return [str(item) for item in parsed if str(item)]
    except json.JSONDecodeError:
        pass
    return [str(value)]


def _merge_json_list(
    existing: Any,
    incoming: Any,
    *,
    normalizer: Callable[[str], str] | None = None,
) -> list[str]:
    merged: list[str] = []
    for item in _json_list(existing) + _json_list(incoming):
        normalized = normalizer(item) if normalizer else item
        item = str(normalized or "").strip()
        if item and item not in merged:
            merged.append(item)
    return merged


def normalize_category_path(path: str) -> str:
    parts = [segment.strip() for segment in str(path or "").split("/") if segment.strip()]
    if not parts:
        return ""
    parts = _collapse_repeated_parts(parts)
    deduped: list[str] = []
    for part in parts:
        if not deduped or deduped[-1] != part:
            deduped.append(part)
    return " / ".join(deduped)


def _normalize_json_paths(value: Any) -> list[str]:
    merged: list[str] = []
    for item in _json_list(value):
        normalized = normalize_category_path(item)
        if normalized and normalized not in merged:
            merged.append(normalized)
    return merged


def _collapse_repeated_parts(parts: list[str]) -> list[str]:
    collapsed = list(parts)
    changed = True
    while changed:
        changed = False
        for size in range(len(collapsed) // 2, 0, -1):
            for start in range(0, len(collapsed) - size):
                left = collapsed[start : start + size]
                right = collapsed[start + size : start + size * 2]
                if left and left == right:
                    collapsed = collapsed[: start + size] + collapsed[start + size * 2 :]
                    changed = True
                    break
            if changed:
                break
    return collapsed


def _build_product_raw_hash(payload: dict[str, Any]) -> str:
    ignored = {
        "product_key",
        "matched_category_text",
        "matched_category_path",
        "matched_category_typeids",
        "collected_at",
        "first_seen_at",
        "last_seen_at",
        "updated_at",
        "created_at",
        "raw_hash",
    }
    hash_payload = {
        key: payload.get(key)
        for key in sorted(payload.keys())
        if key not in ignored
    }
    raw = json.dumps(hash_payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _bool_to_int(value: Any) -> int | None:
    if value is None:
        return None
    return 1 if bool(value) else 0


def _safe_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _filter_category_branch(node: dict[str, Any], pattern: str) -> dict[str, Any] | None:
    matches_self = pattern in str(node.get("text") or "").lower() or pattern in str(node.get("path") or "").lower()
    matched_children = [
        child
        for child in (_filter_category_branch(item, pattern) for item in node.get("children", []))
        if child is not None
    ]
    if not matches_self and not matched_children:
        return None
    cloned = dict(node)
    cloned["children"] = matched_children
    return cloned


def prune_category_tree_for_pattern(nodes: list[dict[str, Any]], category_re: str) -> list[dict[str, Any]]:
    matcher = _build_category_matcher(category_re)
    return [item for item in (_prune_category_node(node, matcher) for node in nodes) if item is not None]


def _prune_category_node(
    node: dict[str, Any],
    matcher: Callable[[dict[str, Any]], bool],
) -> dict[str, Any] | None:
    if matcher(node):
        return _clone_category_subtree(node)
    matched_children = [
        child
        for child in (_prune_category_node(item, matcher) for item in node.get("children", []))
        if child is not None
    ]
    if not matched_children:
        return None
    cloned = dict(node)
    cloned["children"] = matched_children
    return cloned


def _clone_category_subtree(node: dict[str, Any]) -> dict[str, Any]:
    cloned = dict(node)
    cloned["children"] = [_clone_category_subtree(child) for child in node.get("children", [])]
    return cloned


def _build_category_matcher(category_re: str) -> Callable[[dict[str, Any]], bool]:
    pattern = (category_re or "").strip()
    if not pattern:
        return lambda node: True
    try:
        compiled = re.compile(pattern, re.IGNORECASE)
    except re.error:
        lowered = pattern.lower()
        return lambda node: lowered in str(node.get("text") or "").lower() or lowered in str(node.get("path") or "").lower()
    return lambda node: bool(
        compiled.search(str(node.get("text") or "")) or compiled.search(str(node.get("path") or ""))
    )
