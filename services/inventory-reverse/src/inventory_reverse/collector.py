from __future__ import annotations

import json
import logging
import threading
from datetime import UTC, datetime
from typing import Any

from inventory_reverse.auth import (
    CATEGORY_URL,
    CUSTOM_FIELDS_SCRIPT_URL,
    PAGER_URL,
    PRICE_MANAGE_URL,
    AuthService,
    build_business_ajax_headers,
    build_business_page_headers,
    build_business_script_headers,
)
from inventory_reverse.config import DEFAULT_PAGE_SIZE, sanitize_text
from inventory_reverse.http_client import RequestFailed, RetryingHttpClient
from inventory_reverse.parsers import (
    build_legacy_product_query_payload,
    build_product_query_payload,
    collect_category_nodes,
    collect_matched_text_nodes,
    derive_product_key,
    extract_column_mapping,
    parse_category_tree,
    parse_carpa_language,
    parse_product_page,
    resolve_primary_price_config,
)
from inventory_reverse.repository import DatabaseRepository, utc_now_iso
from inventory_reverse.schemas import CategoryNode


LOGGER = logging.getLogger(__name__)


class AlreadyRunningError(RuntimeError):
    pass


class InventoryCollector:
    def __init__(
        self,
        repository: DatabaseRepository,
        auth_service: AuthService,
        http_client: RetryingHttpClient,
    ) -> None:
        self.repository = repository
        self.auth_service = auth_service
        self.http_client = http_client
        self._lock = threading.Lock()
        self._last_error: str | None = None

    @property
    def last_error(self) -> str | None:
        return self._last_error

    def is_running(self) -> bool:
        return self._lock.locked() or self.repository.has_running_run()

    def fetch_category_tree(
        self,
        run_id: int | None = None,
    ) -> tuple[Any, str | None, str, dict[str, str]]:
        last_error = ""
        price_manage_text = ""
        custom_mapping = self.fetch_custom_field_mapping(run_id=run_id)
        response = self.http_client.request(
            "POST",
            PRICE_MANAGE_URL,
            headers=build_business_page_headers(),
            data={"__Params": self._build_price_manage_open_params()},
            run_id=run_id,
            phase="category_fetch",
        )
        price_manage_text = response.text
        try:
            tree, page_id = parse_category_tree(price_manage_text)
            column_mapping = extract_column_mapping(price_manage_text)
            column_mapping.update(custom_mapping)
            return tree, page_id, price_manage_text, column_mapping
        except Exception as exc:
            last_error = sanitize_text(str(exc), limit=300)
            if run_id is not None:
                self.repository.log_request(
                    run_id=run_id,
                    phase="category_parse_fallback",
                    method="PARSE",
                    url=PRICE_MANAGE_URL,
                    success=False,
                    retry_count=0,
                    error_summary=f"PriceManage parse failed: {last_error}",
                    response_preview=price_manage_text[:300],
                )

        fallback_response = self.http_client.request(
            "GET",
            CATEGORY_URL,
            headers=build_business_ajax_headers(),
            run_id=run_id,
            phase="category_fetch_fallback",
        )
        tree, page_id = parse_category_tree(fallback_response.text)
        fallback_mapping = dict(custom_mapping)
        if run_id is not None:
            self.repository.log_request(
                run_id=run_id,
                phase="category_fetch_fallback",
                method="PARSE",
                url=CATEGORY_URL,
                success=True,
                retry_count=0,
                error_summary=f"fallback from PriceManage: {last_error or 'unknown parse issue'}",
                response_preview=fallback_response.text[:300],
            )
        return tree, page_id, fallback_response.text, fallback_mapping

    def fetch_custom_field_mapping(self, run_id: int | None = None) -> dict[str, str]:
        try:
            response = self.http_client.request(
                "GET",
                CUSTOM_FIELDS_SCRIPT_URL,
                headers=build_business_script_headers(),
                run_id=run_id,
                phase="custom_fields_fetch",
            )
        except RequestFailed:
            return {}

        try:
            mapping = parse_carpa_language(response.text)
            if run_id is not None:
                self.repository.log_request(
                    run_id=run_id,
                    phase="custom_fields_parse",
                    method="PARSE",
                    url=CUSTOM_FIELDS_SCRIPT_URL,
                    success=True,
                    retry_count=0,
                    error_summary=f"mapping_count={len(mapping)}",
                    response_preview=sanitize_text(str(list(mapping.items())[:8]), limit=300),
                )
            return mapping
        except Exception as exc:
            if run_id is not None:
                self.repository.log_request(
                    run_id=run_id,
                    phase="custom_fields_parse",
                    method="PARSE",
                    url=CUSTOM_FIELDS_SCRIPT_URL,
                    success=False,
                    retry_count=0,
                    error_summary=sanitize_text(str(exc), limit=300),
                    response_preview=response.text[:300],
                )
            return {}

    def filter_categories(self, category_re: str, run_id: int | None = None) -> list[CategoryNode]:
        tree, page_id, raw_text, column_mapping = self.fetch_category_tree(run_id=run_id)
        all_nodes = collect_category_nodes(tree, page_id=page_id)
        nodes = collect_matched_text_nodes(tree, category_re, page_id)
        self.repository.upsert_category_nodes(all_nodes)
        price_config = resolve_primary_price_config(column_mapping)
        self.repository.save_settings(
            {
                "price_column_mapping_json": json.dumps(column_mapping, ensure_ascii=False),
                "primary_price_field": price_config["field"],
                "primary_price_label": price_config["label"],
                "has_explicit_wholesale_price": "1" if price_config["has_explicit_wholesale_price"] else "0",
                "price_field_note": price_config["note"],
            }
        )
        if run_id is not None:
            preview = [
                {
                    "text": node.text,
                    "path": node.path,
                    "id": node.data_id,
                    "typeid": node.typeid,
                }
                for node in nodes[:5]
            ]
            self.repository.log_request(
                run_id=run_id,
                phase="category_parse_debug",
                method="PARSE",
                url=PRICE_MANAGE_URL if "tvCate" in raw_text else CATEGORY_URL,
                success=True,
                retry_count=0,
                error_summary=(
                    f"category response length={len(raw_text)} page_id={page_id or 'fallback'} "
                    f"data_source_type={type(tree).__name__} total_node_count={len(all_nodes)} "
                    f"column_mapping_count={len(column_mapping)} matched_node_count_raw={len(nodes)}"
                ),
                response_preview=sanitize_text(str(preview), limit=300),
            )
        return nodes

    def collect_from_settings(
        self,
        trigger_source: str = "manual",
        *,
        category_re: str | None = None,
        page_size: int = DEFAULT_PAGE_SIZE,
        limit_nodes: int | None = None,
    ) -> dict[str, Any]:
        settings = self.repository.get_settings()
        effective_category_re = category_re or str(settings.get("category_re", "")).strip()
        if not effective_category_re:
            raise RuntimeError("category_re 为空，无法采集")
        return self.collect(
            trigger_source=trigger_source,
            category_re=effective_category_re,
            page_size=page_size,
            limit_nodes=limit_nodes,
        )

    def start_background_collect(
        self,
        trigger_source: str = "manual",
        *,
        category_re: str | None = None,
        page_size: int = DEFAULT_PAGE_SIZE,
        limit_nodes: int | None = None,
    ) -> int:
        if self.is_running():
            raise AlreadyRunningError("已有采集任务正在运行")

        holder: dict[str, int] = {}

        def runner() -> None:
            try:
                result = self.collect_from_settings(
                    trigger_source=trigger_source,
                    category_re=category_re,
                    page_size=page_size,
                    limit_nodes=limit_nodes,
                )
                holder["run_id"] = int(result["id"])
            except Exception as exc:
                LOGGER.warning("background collect failed: %s", exc)

        thread = threading.Thread(target=runner, name="inventory-collector", daemon=True)
        thread.start()
        thread.join(timeout=0.1)
        return int(holder.get("run_id", 0))

    def collect(
        self,
        *,
        trigger_source: str,
        category_re: str,
        page_size: int,
        limit_nodes: int | None = None,
    ) -> dict[str, Any]:
        if not self.repository.is_configured():
            raise RuntimeError("登录配置不完整，无法执行采集")
        if not self._lock.acquire(blocking=False):
            raise AlreadyRunningError("已有采集任务正在运行")

        run_id = self.repository.create_run(trigger_source, category_re, page_size)
        self._last_error = None

        try:
            self.repository.update_run(run_id, stage="login", status="running")
            self.auth_service.relogin(run_id=run_id)

            self.repository.update_run(run_id, stage="category_fetch", status="running")
            raw_nodes = self.filter_categories(category_re, run_id=run_id)
            nodes = self._dedupe_target_nodes(raw_nodes)

            if trigger_source != "smoke":
                limit_nodes = None
            if run_id is not None:
                preview = [
                    {"text": node.text, "path": node.path, "typeid": node.typeid}
                    for node in nodes[:10]
                ]
                self.repository.log_request(
                    run_id=run_id,
                    phase="matching_nodes_debug",
                    method="PARSE",
                    url=PRICE_MANAGE_URL,
                    success=True,
                    retry_count=0,
                    error_summary=(
                        f"matched_node_count_raw={len(raw_nodes)} "
                        f"matched_node_count_deduped={len(nodes)} "
                        f"limit_nodes={limit_nodes if limit_nodes is not None else 'none'}"
                    ),
                    response_preview=sanitize_text(str(preview), limit=300),
                )
            if limit_nodes is not None:
                nodes = nodes[:limit_nodes]
            self.repository.update_run(run_id, stage="matching_nodes", matched_node_count=len(nodes))
            if not nodes:
                message = f"category_re 未匹配任何分类节点: {category_re}"
                self._last_error = message
                self.repository.finalize_run(
                    run_id,
                    status="failed",
                    stage="failed",
                    matched_node_count=0,
                    error_message=message,
                )
                return self.repository.get_run(run_id) or {"id": run_id}

            for node in nodes:
                self.repository.insert_run_node(run_id, node, status="pending")

            requested_pages = 0
            success_pages = 0
            failed_pages = 0
            inserted_total = 0
            updated_total = 0
            unchanged_total = 0
            seen_total = 0
            total_products = 0
            completed_nodes = 0

            for index, node in enumerate(nodes, start=1):
                self.repository.update_run(
                    run_id,
                    stage="collecting_node",
                    current_node_text=node.text,
                    current_node_index=index,
                    completed_node_count=completed_nodes,
                    current_node_product_count=0,
                )
                self.repository.update_run_node(
                    run_id,
                    node.node_key,
                    status="running",
                    started_at=utc_now_iso(),
                )
                summary = self.collect_products_for_node(
                    run_id=run_id,
                    node=node,
                    node_index=index,
                    page_size=page_size,
                )
                requested_pages += summary["requested_pages"]
                success_pages += summary["success_pages"]
                failed_pages += summary["failed_pages"]
                inserted_total += summary["inserted_count"]
                updated_total += summary["updated_count"]
                unchanged_total += summary["unchanged_count"]
                seen_total += summary["seen_count"]
                total_products += summary["total_products"]
                completed_nodes += 1
                self.repository.update_run(
                    run_id,
                    completed_node_count=completed_nodes,
                    current_node_product_count=summary["total_products"],
                    unchanged_count=unchanged_total,
                    seen_count=seen_total,
                )
                node_status = "failed" if summary["failed_pages"] else "success"
                self.repository.update_run_node(
                    run_id,
                    node.node_key,
                    status=node_status,
                    finished_at=utc_now_iso(),
                    page_count=summary["requested_pages"],
                    success_page_count=summary["success_pages"],
                    failed_page_count=summary["failed_pages"],
                    product_count=summary["total_products"],
                    error_message=summary.get("error_message", ""),
                )

            status = "success"
            stage = "success"
            if failed_pages and success_pages:
                status = "partial_success"
                stage = "partial_success"
            elif failed_pages and not success_pages:
                status = "failed"
                stage = "failed"

            self.repository.finalize_run(
                run_id,
                status=status,
                stage=stage,
                matched_node_count=len(nodes),
                completed_node_count=completed_nodes,
                requested_page_count=requested_pages,
                success_page_count=success_pages,
                failed_page_count=failed_pages,
                inserted_count=inserted_total,
                updated_count=updated_total,
                unchanged_count=unchanged_total,
                seen_count=seen_total,
                total_product_count=total_products,
                error_message=self._last_error,
            )
            self.repository.recalculate_category_counts()
            return self.repository.get_run(run_id) or {"id": run_id}
        except Exception as exc:
            self._last_error = sanitize_text(str(exc), limit=500)
            self.repository.finalize_run(
                run_id,
                status="failed",
                stage="failed",
                error_message=self._last_error,
            )
            raise
        finally:
            self._lock.release()

    def collect_products_for_node(
        self,
        *,
        run_id: int,
        node: CategoryNode,
        node_index: int,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> dict[str, int | str]:
        first = 0
        requested_pages = 0
        success_pages = 0
        failed_pages = 0
        inserted_count = 0
        updated_count = 0
        unchanged_count = 0
        seen_count = 0
        total_products = 0
        item_count: int | None = None
        error_message = ""

        while True:
            requested_pages += 1
            page_started_at = datetime.now(tz=UTC)
            self.repository.update_run(
                run_id,
                stage="collecting_page",
                current_node_text=node.text,
                current_node_index=node_index,
                requested_page_count=requested_pages - 1,
                current_node_product_count=total_products,
            )
            page_row_id = self.repository.create_run_page(
                run_id,
                node.node_key,
                node.text,
                node.data_id,
                first,
                page_size,
                status="running",
                attempts=1,
            )
            payload = build_product_query_payload(node, first=first, count=page_size)

            try:
                response = self._request_product_page(run_id=run_id, payload=payload, phase="collect_page")
                items, item_count = parse_product_page(response.text)
                enriched = [self._enrich_product(item, node) for item in items]
                self.repository.update_run(run_id, stage="saving_products")
                upsert_stats = self.repository.upsert_products(enriched)
                inserted_count += upsert_stats["inserted_count"]
                updated_count += upsert_stats["updated_count"]
                unchanged_count += upsert_stats["unchanged_count"]
                seen_count += upsert_stats["seen_count"]
                page_count = len(enriched)
                total_products += page_count
                success_pages += 1
                self.repository.update_run_page(
                    page_row_id,
                    status="success",
                    item_count=item_count,
                    returned_count=page_count,
                    retry_count=0,
                    attempts=1,
                    http_status=response.status_code,
                    finished_at=utc_now_iso(),
                    duration_seconds=max(0.0, (datetime.now(tz=UTC) - page_started_at).total_seconds()),
                )
                self.repository.update_run(
                    run_id,
                    stage="collecting_node",
                    requested_page_count=requested_pages,
                    success_page_count=success_pages,
                    failed_page_count=failed_pages,
                    inserted_count=inserted_count,
                    updated_count=updated_count,
                    unchanged_count=unchanged_count,
                    seen_count=seen_count,
                    total_product_count=total_products,
                    current_node_product_count=total_products,
                )
                if page_count < page_size:
                    break
                if item_count is not None and first + page_size >= item_count:
                    break
                if page_count == 0:
                    break
                first += page_size
            except RequestFailed as exc:
                legacy_payload = build_legacy_product_query_payload(node, first=first, count=page_size)
                fallback_error = sanitize_text(str(exc), limit=500)
                self.repository.log_request(
                    run_id=run_id,
                    phase="collect_page_fallback",
                    method="POST",
                    url=PAGER_URL,
                    success=False,
                    retry_count=0,
                    error_summary=f"switching to legacy payload after A version failure: {fallback_error}",
                    response_preview=sanitize_text(str(payload), limit=300),
                )
                try:
                    response = self._request_product_page(
                        run_id=run_id,
                        payload=legacy_payload,
                        phase="collect_page_legacy",
                    )
                    items, item_count = parse_product_page(response.text)
                    enriched = [self._enrich_product(item, node) for item in items]
                    self.repository.update_run(run_id, stage="saving_products")
                    upsert_stats = self.repository.upsert_products(enriched)
                    inserted_count += upsert_stats["inserted_count"]
                    updated_count += upsert_stats["updated_count"]
                    unchanged_count += upsert_stats["unchanged_count"]
                    seen_count += upsert_stats["seen_count"]
                    page_count = len(enriched)
                    total_products += page_count
                    success_pages += 1
                    self.repository.update_run_page(
                        page_row_id,
                        status="success",
                        item_count=item_count,
                        returned_count=page_count,
                        retry_count=0,
                        attempts=2,
                        http_status=response.status_code,
                        finished_at=utc_now_iso(),
                        duration_seconds=max(0.0, (datetime.now(tz=UTC) - page_started_at).total_seconds()),
                    )
                    self.repository.update_run(
                        run_id,
                        stage="collecting_node",
                        requested_page_count=requested_pages,
                        success_page_count=success_pages,
                        failed_page_count=failed_pages,
                        inserted_count=inserted_count,
                        updated_count=updated_count,
                        unchanged_count=unchanged_count,
                        seen_count=seen_count,
                        total_product_count=total_products,
                        current_node_product_count=total_products,
                    )
                    if page_count < page_size:
                        break
                    if item_count is not None and first + page_size >= item_count:
                        break
                    if page_count == 0:
                        break
                    first += page_size
                except RequestFailed as legacy_exc:
                    failed_pages += 1
                    error_message = sanitize_text(str(legacy_exc), limit=500)
                    self._last_error = error_message
                    self.repository.update_run_page(
                        page_row_id,
                        status="failed",
                        error_message=error_message,
                        attempts=2,
                        finished_at=utc_now_iso(),
                        duration_seconds=max(0.0, (datetime.now(tz=UTC) - page_started_at).total_seconds()),
                    )
                    self.repository.update_run(
                        run_id,
                        stage="failed",
                        requested_page_count=requested_pages,
                        success_page_count=success_pages,
                        failed_page_count=failed_pages,
                        current_node_product_count=total_products,
                        error_message=error_message,
                    )
                    LOGGER.warning("collect page failed node=%s first=%s err=%s", node.node_key, first, legacy_exc)
                    break

        return {
            "requested_pages": requested_pages,
            "success_pages": success_pages,
            "failed_pages": failed_pages,
            "inserted_count": inserted_count,
            "updated_count": updated_count,
            "unchanged_count": unchanged_count,
            "seen_count": seen_count,
            "total_products": total_products,
            "error_message": error_message,
        }

    def _dedupe_target_nodes(self, nodes: list[CategoryNode]) -> list[CategoryNode]:
        selected: list[CategoryNode] = []
        selected_paths: list[str] = []
        for node in nodes:
            normalized_path = f"{node.path} /" if node.path else ""
            if any(normalized_path.startswith(f"{path} /") or node.path == path for path in selected_paths):
                continue
            selected.append(node)
            selected_paths.append(node.path)
        return selected

    def _request_product_page(
        self,
        *,
        run_id: int,
        payload: dict[str, Any],
        phase: str,
    ):
        return self.http_client.request(
            "POST",
            PAGER_URL,
            headers=build_business_ajax_headers(),
            json_data=payload,
            run_id=run_id,
            phase=phase,
        )

    def _build_price_manage_open_params(self) -> str:
        return (
            '{"typeid":"00000","id":"0","parid":0,"partypeid":"-1",'
            '"fullname":"全部分类","name":"","isclass":true,"leveal":0,"sonnum":0}'
        )

    def _enrich_product(self, item: dict[str, Any], node: CategoryNode) -> dict[str, Any]:
        record = dict(item)
        record["product_key"] = derive_product_key(record)
        record["matched_category_text"] = [node.text]
        record["matched_category_path"] = [node.path]
        record["matched_category_typeids"] = [node.typeid]
        record["collected_at"] = utc_now_iso()
        record["source_modifiedtime_ms"] = record.get("source_modifiedtime_ms") or record.get("modifiedtime_ms")
        record["source_modifiedtime_iso"] = record.get("source_modifiedtime_iso") or record.get("modifiedtime_iso")
        if not record.get("parid"):
            record["parid"] = node.data_id
        if not record.get("partypeid"):
            record["partypeid"] = node.typeid
        return record

    def data_freshness_seconds(self) -> int | None:
        settings = self.repository.get_settings()
        last_collect_at = str(settings.get("last_collect_at") or "").strip()
        if not last_collect_at:
            return None
        delta = datetime.now(tz=UTC) - datetime.fromisoformat(last_collect_at)
        return int(delta.total_seconds())
