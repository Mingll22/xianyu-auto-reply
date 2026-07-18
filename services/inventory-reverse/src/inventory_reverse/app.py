from __future__ import annotations

import logging
import math
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any

from fastapi import FastAPI, Form, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from inventory_reverse.auth import AuthService
from inventory_reverse.api_models import CategoryTreeOpenAPI, ProductDetailOpenAPI, ProductPageOpenAPI
from inventory_reverse.collector import AlreadyRunningError, InventoryCollector
from inventory_reverse.config import DEFAULT_PAGE_SIZE, format_cn_datetime, format_percent, get_paths, mask_secret, sanitize_text
from inventory_reverse.exporters import export_products_csv, export_products_xlsx, make_export_path
from inventory_reverse.http_client import RetryingHttpClient
from inventory_reverse.repository import DatabaseRepository
from inventory_reverse.scheduler import CollectorScheduler


logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI):
    paths = get_paths()
    repository = DatabaseRepository(paths.db_path)
    repository.init_db()
    repository.recalculate_category_counts()
    auth_service = AuthService(repository)
    http_client = RetryingHttpClient(auth_service, repository)
    collector = InventoryCollector(repository, auth_service, http_client)
    scheduler = CollectorScheduler(repository, collector)

    app.state.paths = paths
    app.state.repository = repository
    app.state.auth_service = auth_service
    app.state.http_client = http_client
    app.state.collector = collector
    app.state.scheduler = scheduler
    scheduler.start()
    try:
        yield
    finally:
        scheduler.shutdown()


app = FastAPI(title="Inventory Reverse", lifespan=lifespan)
paths = get_paths()
templates = Jinja2Templates(directory=str(paths.project_root / "src/inventory_reverse/templates"))
templates.env.filters["percent"] = format_percent
templates.env.filters["cn_datetime"] = format_cn_datetime
app.mount("/static", StaticFiles(directory=str(paths.project_root / "src/inventory_reverse/static")), name="static")


def services(request: Request) -> tuple[DatabaseRepository, InventoryCollector, CollectorScheduler]:
    return request.app.state.repository, request.app.state.collector, request.app.state.scheduler


def _duration_seconds(started_at: str | None, finished_at: str | None) -> float | None:
    if not started_at or not finished_at:
        return None
    try:
        return round((datetime.fromisoformat(finished_at) - datetime.fromisoformat(started_at)).total_seconds(), 3)
    except ValueError:
        return None


def _coerce_int_param(value: str | int | None, default: int, *, minimum: int = 0, maximum: int | None = None) -> int:
    try:
        parsed = int(str(value))
    except (TypeError, ValueError):
        parsed = default
    if parsed < minimum:
        parsed = minimum
    if maximum is not None:
        parsed = min(parsed, maximum)
    return parsed


def _coerce_bool_param(value: str | bool | None) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _safe_settings(repository: DatabaseRepository) -> dict[str, Any]:
    settings = repository.get_settings()
    safe_settings = dict(settings)
    safe_settings["password_plain"] = ""
    safe_settings["password_mask"] = mask_secret(str(settings.get("password_plain") or ""))
    return safe_settings


def _price_display_config(repository: DatabaseRepository) -> dict[str, Any]:
    return repository.price_display_config()


def _pagination_meta(*, total: int, limit: int, offset: int) -> dict[str, Any]:
    safe_limit = max(10, min(int(limit or 50), 200))
    safe_offset = max(0, int(offset or 0))
    total_pages = max(1, math.ceil(total / safe_limit)) if safe_limit else 1
    current_page = min(total_pages, (safe_offset // safe_limit) + 1) if safe_limit else 1
    return {
        "total": total,
        "limit": safe_limit,
        "offset": safe_offset,
        "current_page": current_page,
        "total_pages": total_pages,
        "has_prev": safe_offset > 0,
        "has_next": safe_offset + safe_limit < total,
    }


def _count_tree_nodes(items: list[dict[str, Any]]) -> int:
    return sum(1 + _count_tree_nodes(item.get("children", [])) for item in items)


def display_category_path(path: str | None) -> str:
    raw = str(path or "").strip()
    if not raw:
        return "-"
    if raw == "全部分类":
        return "全部商品"
    prefix = "全部分类 / "
    if raw.startswith(prefix):
        trimmed = raw[len(prefix):].strip()
        return trimmed or "全部商品"
    return raw


def compact_category_path(path: str | None, max_parts: int = 2) -> str:
    display = display_category_path(path)
    if display in {"-", "全部商品"}:
        return display
    parts = [part.strip() for part in str(display).split("/") if part.strip()]
    if len(parts) <= max_parts:
        return " / ".join(parts)
    return " / ".join(parts[-max_parts:])


def _decorate_product(product: dict[str, Any], updated_cutoff: str = "") -> dict[str, Any]:
    item = dict(product)
    item["first_seen_at_display"] = format_cn_datetime(item.get("first_seen_at"))
    item["last_seen_at_display"] = format_cn_datetime(item.get("last_seen_at"))
    item["updated_at_display"] = format_cn_datetime(item.get("updated_at"))
    item["source_modifiedtime_display"] = format_cn_datetime(item.get("source_modifiedtime_iso") or item.get("modifiedtime_iso"))
    item["collected_at_display"] = format_cn_datetime(item.get("collected_at"))
    item["modifiedtime_display"] = format_cn_datetime(item.get("modifiedtime_iso"))
    item["matched_category_path_display"] = [
        display_category_path(path) for path in item.get("matched_category_path") or []
    ]
    item["matched_category_path_compact"] = [
        compact_category_path(path) for path in item.get("matched_category_path") or []
    ]
    item["matched_category_text_display"] = [
        display_category_path(path) for path in item.get("matched_category_text") or []
    ]
    is_recently_updated = bool(updated_cutoff) and str(item.get("updated_at") or "") >= str(updated_cutoff)
    item["is_recently_updated"] = is_recently_updated
    item["data_state"] = "updated" if is_recently_updated else "old"
    return item


def _decorate_log(log: dict[str, Any]) -> dict[str, Any]:
    item = dict(log)
    item["created_at_display"] = format_cn_datetime(item.get("created_at"))
    return item


def _decorate_run(run: dict[str, Any]) -> dict[str, Any]:
    item = dict(run)
    item["started_at_display"] = format_cn_datetime(item.get("started_at"))
    item["finished_at_display"] = format_cn_datetime(item.get("finished_at"))
    item["last_progress_at_display"] = format_cn_datetime(item.get("last_progress_at"))
    item["created_at_display"] = format_cn_datetime(item.get("created_at"))
    if isinstance(item.get("nodes"), list):
        item["nodes"] = [_decorate_run_node(node) for node in item["nodes"]]
    if isinstance(item.get("pages"), list):
        item["pages"] = [_decorate_run_page(page) for page in item["pages"]]
    return item


def _decorate_run_node(node: dict[str, Any]) -> dict[str, Any]:
    item = dict(node)
    item["started_at_display"] = format_cn_datetime(item.get("started_at"))
    item["finished_at_display"] = format_cn_datetime(item.get("finished_at"))
    item["created_at_display"] = format_cn_datetime(item.get("created_at"))
    return item


def _decorate_run_page(page: dict[str, Any]) -> dict[str, Any]:
    item = dict(page)
    item["started_at_display"] = format_cn_datetime(item.get("started_at"))
    item["finished_at_display"] = format_cn_datetime(item.get("finished_at"))
    item["created_at_display"] = format_cn_datetime(item.get("created_at"))
    return item


def _decorate_status_payload(payload: dict[str, Any]) -> dict[str, Any]:
    status = dict(payload)
    status["last_collect_at_display"] = format_cn_datetime(status.get("last_collect_at"))
    status["last_success_at_display"] = format_cn_datetime(status.get("last_success_at"))
    status["last_login_at_display"] = format_cn_datetime(status.get("last_login_at"))
    status["next_run_at_display"] = format_cn_datetime(status.get("next_run_at"))
    status["last_run"] = _decorate_run(status.get("last_run") or {})
    progress = dict(status.get("progress") or {})
    progress["last_progress_at_display"] = format_cn_datetime(progress.get("last_progress_at"))
    status["progress"] = progress
    return status


def status_payload(request: Request) -> dict[str, Any]:
    repository, collector, scheduler = services(request)
    settings = repository.get_settings()
    last_run = repository.latest_run() or {}
    last_success = repository.latest_success_run() or {}
    auth_status = repository.auth_status()
    last_error = None
    if last_run and last_run.get("status") == "failed":
        last_error = last_run.get("error_message")
    elif collector.last_error:
        last_error = collector.last_error

    payload = {
        "configured": repository.is_configured(),
        "scheduler_running": scheduler.is_running(),
        "collect_running": collector.is_running(),
        "last_collect_at": settings.get("last_collect_at") or None,
        "last_success_at": last_success.get("finished_at"),
        "last_login_status": auth_status.get("last_login_status"),
        "last_login_at": auth_status.get("last_login_at"),
        "last_login_error": auth_status.get("last_login_error"),
        "masked_session_id": auth_status.get("masked_session_id"),
        "last_error": last_error,
        "product_count": repository.product_count(),
        "data_freshness_seconds": collector.data_freshness_seconds(),
        "next_run_at": scheduler.next_run_at(),
        "last_run": last_run,
        "progress": {
            "stage": last_run.get("stage"),
            "matched_node_count": last_run.get("matched_node_count", 0),
            "completed_node_count": last_run.get("completed_node_count", 0),
            "current_node_text": last_run.get("current_node_text"),
            "current_node_index": last_run.get("current_node_index", 0),
            "current_node_product_count": last_run.get("current_node_product_count", 0),
            "requested_page_count": last_run.get("requested_page_count", 0),
            "success_page_count": last_run.get("success_page_count", 0),
            "failed_page_count": last_run.get("failed_page_count", 0),
            "inserted_count": last_run.get("inserted_count", 0),
            "updated_count": last_run.get("updated_count", 0),
            "unchanged_count": last_run.get("unchanged_count", 0),
            "seen_count": last_run.get("seen_count", 0),
            "total_product_count": last_run.get("total_product_count", 0),
            "last_progress_at": last_run.get("last_progress_at"),
            "error_message": last_run.get("error_message"),
        },
    }
    return _decorate_status_payload(payload)


def build_page_context(request: Request, active_page: str, **context: Any) -> dict[str, Any]:
    base = {
        "request": request,
        "status": status_payload(request),
        "active_page": active_page,
        "initial_drawer_url": "",
        "initial_drawer_title": "",
    }
    base.update(context)
    return base


def _resolve_initial_drawer(drawer: str | None, title: str | None = None) -> tuple[str, str]:
    drawer_name = str(drawer or "").strip()
    if drawer_name == "settings":
        return "/partials/settings", title or "配置"
    return "", title or ""


def _normalize_run_detail(run: dict[str, Any]) -> dict[str, Any]:
    nodes = []
    for node in run.get("nodes", []):
        item = dict(node)
        item["duration_seconds"] = _duration_seconds(item.get("started_at"), item.get("finished_at"))
        nodes.append(item)
    pages = []
    for page in run.get("pages", []):
        item = dict(page)
        item["display_duration_seconds"] = item.get("duration_seconds") or _duration_seconds(
            item.get("started_at"),
            item.get("finished_at"),
        )
        pages.append(item)
    return _decorate_run({**run, "nodes": nodes, "pages": pages})


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request) -> HTMLResponse:
    repository, _, _ = services(request)
    runs, _ = repository.paged_runs(limit=8, offset=0)
    logs, _ = repository.paged_request_logs(limit=8, offset=0, only_failed=True)
    initial_drawer_url, initial_drawer_title = _resolve_initial_drawer(
        request.query_params.get("drawer", ""),
        request.query_params.get("drawer_title", ""),
    )
    context = build_page_context(
        request,
        "workspace",
        settings=_safe_settings(repository),
        product_count=repository.product_count(),
        recent_runs=[_decorate_run(run) for run in runs],
        recent_logs=[_decorate_log(log) for log in logs],
        initial_drawer_url=initial_drawer_url,
        initial_drawer_title=initial_drawer_title,
        saved=request.query_params.get("saved"),
        auth=request.query_params.get("auth"),
    )
    return templates.TemplateResponse(request=request, name="dashboard.html", context=context)


@app.get("/settings", response_class=HTMLResponse)
def settings_page() -> RedirectResponse:
    return RedirectResponse(url="/?drawer=settings", status_code=307)


@app.post("/settings")
def save_settings(
    request: Request,
    company_name: str = Form(""),
    username_plain: str = Form(""),
    password_plain: str = Form(""),
    category_re: str = Form("网球拍"),
    interval_minutes: int = Form(60),
) -> RedirectResponse:
    repository, _, scheduler = services(request)
    auth_service = request.app.state.auth_service
    repository.save_settings(
        {
            "company_name": company_name.strip(),
            "username_plain": username_plain.strip(),
            "password_plain": password_plain,
            "category_re": category_re.strip(),
            "interval_minutes": max(1, interval_minutes),
        }
    )
    auth_result = "failed"
    try:
        auth_service.relogin()
        repository.save_auth_status(
            success=True,
            masked_session_id=repository.auth_status().get("masked_session_id") or "",
            error_message="",
        )
        auth_result = "success"
    except Exception as exc:
        repository.save_auth_status(success=False, error_message=str(exc))
    scheduler.reload()
    return RedirectResponse(url=f"/?drawer=settings&saved=1&auth={auth_result}", status_code=303)


@app.post("/api/settings")
def api_save_settings(
    request: Request,
    company_name: str = Form(""),
    username_plain: str = Form(""),
    password_plain: str = Form(""),
    category_re: str = Form("网球拍"),
    interval_minutes: int = Form(60),
) -> dict[str, Any]:
    repository, _, scheduler = services(request)
    auth_service = request.app.state.auth_service
    repository.save_settings(
        {
            "company_name": company_name.strip(),
            "username_plain": username_plain.strip(),
            "password_plain": password_plain,
            "category_re": category_re.strip(),
            "interval_minutes": max(1, interval_minutes),
        }
    )
    try:
        auth_service.relogin()
        repository.save_auth_status(
            success=True,
            masked_session_id=repository.auth_status().get("masked_session_id") or "",
            error_message="",
        )
        scheduler.reload()
        return {"success": True, "message": "保存成功，已自动验登"}
    except Exception as exc:
        scheduler.reload()
        repository.save_auth_status(success=False, error_message=str(exc))
        return {"success": False, "message": sanitize_text(str(exc), limit=300)}


@app.get("/products", response_class=HTMLResponse)
def products_page(request: Request) -> HTMLResponse:
    repository, _, _ = services(request)
    settings = repository.get_settings()
    context = build_page_context(
        request,
        "products",
        settings=_safe_settings(repository),
        price_display=_price_display_config(repository),
        field_labels=repository.price_column_mapping(),
        default_category_re=settings.get("category_re", ""),
        initial_query={
            "q": request.query_params.get("q", ""),
            "only_in_stock": _coerce_bool_param(request.query_params.get("only_in_stock")),
            "only_updated": _coerce_bool_param(request.query_params.get("only_updated")),
            "limit": _coerce_int_param(request.query_params.get("limit"), 50, minimum=10, maximum=200),
            "offset": _coerce_int_param(request.query_params.get("offset"), 0, minimum=0),
            "category_typeid": request.query_params.get("category_typeid", "00000") or "00000",
            "include_children": _coerce_bool_param(request.query_params.get("include_children", "1")),
        },
    )
    return templates.TemplateResponse(request=request, name="products.html", context=context)


@app.get("/runs", response_class=HTMLResponse)
def runs_page(request: Request) -> HTMLResponse:
    repository, _, _ = services(request)
    current_run = repository.latest_run()
    context = build_page_context(
        request,
        "runs",
        current_run=_decorate_run(current_run) if current_run else None,
        initial_query={
            "limit": _coerce_int_param(request.query_params.get("limit"), 50, minimum=10, maximum=200),
            "offset": _coerce_int_param(request.query_params.get("offset"), 0, minimum=0),
        },
    )
    return templates.TemplateResponse(request=request, name="runs.html", context=context)


@app.get("/runs/{run_id}", response_class=HTMLResponse)
def run_detail_page(request: Request, run_id: int) -> HTMLResponse:
    repository, _, _ = services(request)
    run = repository.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run 不存在")
    context = build_page_context(request, "runs", run=_normalize_run_detail(run))
    return templates.TemplateResponse(request=request, name="run_detail.html", context=context)


@app.get("/logs", response_class=HTMLResponse)
def logs_page(request: Request, only_failed: bool = False) -> HTMLResponse:
    context = build_page_context(
        request,
        "logs",
        only_failed=only_failed,
        initial_query={
            "limit": _coerce_int_param(request.query_params.get("limit"), 50, minimum=10, maximum=200),
            "offset": _coerce_int_param(request.query_params.get("offset"), 0, minimum=0),
            "only_failed": only_failed,
        },
    )
    return templates.TemplateResponse(request=request, name="logs.html", context=context)


@app.get("/partials/settings", response_class=HTMLResponse)
def partial_settings(request: Request) -> HTMLResponse:
    repository, _, _ = services(request)
    return templates.TemplateResponse(
        request=request,
        name="partials/settings_drawer.html",
        context=build_page_context(request, "workspace", settings=_safe_settings(repository)),
    )


@app.get("/partials/products/{product_id}", response_class=HTMLResponse)
def partial_product_detail(request: Request, product_id: str) -> HTMLResponse:
    repository, _, _ = services(request)
    product = repository.get_product(product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="商品不存在")
    return templates.TemplateResponse(
        request=request,
        name="partials/product_drawer.html",
        context=build_page_context(
            request,
            "products",
            product=_decorate_product(product),
            price_display=_price_display_config(repository),
            field_labels=repository.price_column_mapping(),
        ),
    )


@app.get("/partials/runs/{run_id}", response_class=HTMLResponse)
def partial_run_detail(request: Request, run_id: int) -> HTMLResponse:
    repository, _, _ = services(request)
    run = repository.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run 不存在")
    return templates.TemplateResponse(
        request=request,
        name="partials/run_drawer.html",
        context=build_page_context(request, "runs", run=_normalize_run_detail(run)),
    )


@app.get("/partials/logs/{log_id}", response_class=HTMLResponse)
def partial_log_detail(request: Request, log_id: int) -> HTMLResponse:
    repository, _, _ = services(request)
    log = repository.get_request_log(log_id)
    if log is None:
        raise HTTPException(status_code=404, detail="日志不存在")
    return templates.TemplateResponse(
        request=request,
        name="partials/log_drawer.html",
        context=build_page_context(request, "logs", log=_decorate_log(log)),
    )


@app.get("/partials/categories/{category_id}", response_class=HTMLResponse)
def partial_category_detail(request: Request, category_id: str) -> HTMLResponse:
    repository, _, _ = services(request)
    category = repository.get_category(category_id)
    if category is None:
        raise HTTPException(status_code=404, detail="分类不存在")
    return templates.TemplateResponse(
        request=request,
        name="partials/category_drawer.html",
        context=build_page_context(request, "products", category=category),
    )


@app.get("/api/health")
def api_health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/status")
def api_status(request: Request) -> dict[str, Any]:
    return status_payload(request)


@app.post("/api/auth/test")
def api_auth_test(request: Request) -> dict[str, Any]:
    auth_service = request.app.state.auth_service
    try:
        return auth_service.test_login()
    except Exception as exc:
        request.app.state.repository.save_auth_status(success=False, error_message=str(exc))
        return {
            "success": False,
            "last_login_at": request.app.state.repository.auth_status().get("last_login_at"),
            "error_message": sanitize_text(str(exc), limit=300),
        }


@app.get("/api/categories")
def api_categories(request: Request) -> list[dict[str, Any]]:
    repository, _, _ = services(request)
    return repository.list_categories()


@app.get("/api/categories/tree", responses={200: {"model": CategoryTreeOpenAPI, "description": "分类树"}})
def api_categories_tree(request: Request, q: str = "", scope: str = "configured") -> dict[str, Any]:
    repository, _, _ = services(request)
    settings = repository.get_settings()
    effective_scope = "all" if scope == "all" else "configured"
    configured_category_re = str(settings.get("category_re") or "").strip()
    tree = repository.category_tree(
        q=q,
        scope=effective_scope,
        category_re=configured_category_re,
    )
    return {
        "configured_category_re": configured_category_re,
        "scope": effective_scope,
        "items": tree,
        "total": _count_tree_nodes(tree),
        "all_total": len(repository.list_categories()),
    }


@app.get("/api/categories/{category_id}")
def api_category_detail(request: Request, category_id: str) -> dict[str, Any]:
    repository, _, _ = services(request)
    category = repository.get_category(category_id)
    if category is None:
        raise HTTPException(status_code=404, detail="分类不存在")
    return category


@app.get("/api/products", responses={200: {"model": ProductPageOpenAPI, "description": "商品分页"}})
def api_products(
    request: Request,
    q: str = "",
    category_re: str = "",
    brand: str = "",
    usercode: str = "",
    fullname: str = "",
    category_typeid: str = "",
    include_children: str = "1",
    limit: str = "50",
    offset: str = "0",
    sort: str = "-updated_at",
    only_in_stock: str = "",
    only_updated: str = "",
    updated_after: str = "",
) -> dict[str, Any]:
    repository, collector, _ = services(request)
    safe_limit = _coerce_int_param(limit, 50, minimum=10, maximum=200)
    safe_offset = _coerce_int_param(offset, 0, minimum=0)
    include_children_value = _coerce_bool_param(include_children)
    only_in_stock_value = _coerce_bool_param(only_in_stock)
    only_updated_value = _coerce_bool_param(only_updated)
    latest_success = repository.latest_success_run() or {}
    updated_after_value = updated_after
    if only_updated_value and not updated_after_value:
        updated_after_value = str(latest_success.get("started_at") or latest_success.get("finished_at") or "")
    items, total = repository.list_products(
        q=q,
        category_re=category_re,
        brand=brand,
        usercode=usercode,
        fullname=fullname,
        category_typeid=category_typeid,
        include_children=include_children_value,
        limit=safe_limit,
        offset=safe_offset,
        sort=sort,
        only_in_stock=only_in_stock_value,
        only_updated=only_updated_value,
        updated_after=updated_after_value,
    )
    settings = repository.get_settings()
    field_labels = repository.price_column_mapping()
    updated_cutoff = str(latest_success.get("started_at") or latest_success.get("finished_at") or "")
    return {
        "items": [_decorate_product(item, updated_cutoff=updated_cutoff) for item in items],
        **_pagination_meta(total=total, limit=safe_limit, offset=safe_offset),
        "last_collect_at": settings.get("last_collect_at") or None,
        "last_collect_at_display": format_cn_datetime(settings.get("last_collect_at")),
        "data_freshness_seconds": collector.data_freshness_seconds(),
        "price_display": repository.price_display_config(),
        "field_labels": field_labels,
        "only_updated": only_updated_value,
    }


@app.get("/api/products/{product_id}", responses={200: {"model": ProductDetailOpenAPI, "description": "商品详情"}})
def api_product_detail(request: Request, product_id: str) -> dict[str, Any]:
    repository, _, _ = services(request)
    product = repository.get_product(product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="商品不存在")
    return _decorate_product(product)


@app.get("/api/runs")
def api_runs(
    request: Request,
    limit: str = "50",
    offset: str = "0",
) -> dict[str, Any]:
    repository, _, _ = services(request)
    safe_limit = _coerce_int_param(limit, 50, minimum=10, maximum=200)
    safe_offset = _coerce_int_param(offset, 0, minimum=0)
    items, total = repository.paged_runs(limit=safe_limit, offset=safe_offset)
    return {"items": [_decorate_run(item) for item in items], **_pagination_meta(total=total, limit=safe_limit, offset=safe_offset)}


@app.get("/api/runs/{run_id}")
def api_run_detail(request: Request, run_id: int) -> dict[str, Any]:
    repository, _, _ = services(request)
    run = repository.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run 不存在")
    return _normalize_run_detail(run)


@app.post("/api/collect")
def api_collect(
    request: Request,
    category_re: str | None = None,
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=500),
) -> JSONResponse:
    _, collector, _ = services(request)
    try:
        run_id = collector.start_background_collect(
            trigger_source="manual",
            category_re=category_re,
            page_size=page_size,
        )
    except AlreadyRunningError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return JSONResponse({"started": True, "run_id": run_id or None})


@app.get("/api/logs")
def api_logs(
    request: Request,
    only_failed: str = "",
    limit: str = "50",
    offset: str = "0",
) -> dict[str, Any]:
    repository, _, _ = services(request)
    safe_limit = _coerce_int_param(limit, 50, minimum=10, maximum=200)
    safe_offset = _coerce_int_param(offset, 0, minimum=0)
    only_failed_value = _coerce_bool_param(only_failed)
    items, total = repository.paged_request_logs(limit=safe_limit, offset=safe_offset, only_failed=only_failed_value)
    return {
        "items": [_decorate_log(item) for item in items],
        **_pagination_meta(total=total, limit=safe_limit, offset=safe_offset),
        "only_failed": only_failed_value,
    }


@app.get("/api/export/products.csv")
def export_csv(
    request: Request,
    q: str = "",
    category_re: str = "",
    brand: str = "",
    usercode: str = "",
    fullname: str = "",
    category_typeid: str = "",
    include_children: bool = True,
    sort: str = "-updated_at",
    only_in_stock: bool = False,
    only_updated: bool = False,
    updated_after: str = "",
) -> FileResponse:
    repository, _, _ = services(request)
    output_path = make_export_path(request.app.state.paths.exports_dir, "csv")
    latest_success = repository.latest_success_run() or {}
    updated_after_value = updated_after
    if only_updated and not updated_after_value:
        updated_after_value = str(latest_success.get("started_at") or latest_success.get("finished_at") or "")
    records = repository.exportable_products(
        q=q,
        category_re=category_re,
        brand=brand,
        usercode=usercode,
        fullname=fullname,
        category_typeid=category_typeid,
        include_children=include_children,
        sort=sort,
        only_in_stock=only_in_stock,
        only_updated=only_updated,
        updated_after=updated_after_value,
    )
    export_products_csv(records, output_path)
    return FileResponse(output_path, filename=output_path.name, media_type="text/csv; charset=utf-8-sig")


@app.get("/api/export/products.xlsx")
def export_xlsx(
    request: Request,
    q: str = "",
    category_re: str = "",
    brand: str = "",
    usercode: str = "",
    fullname: str = "",
    category_typeid: str = "",
    include_children: bool = True,
    sort: str = "-updated_at",
    only_in_stock: bool = False,
    only_updated: bool = False,
    updated_after: str = "",
) -> FileResponse:
    repository, _, _ = services(request)
    output_path = make_export_path(request.app.state.paths.exports_dir, "xlsx")
    latest_success = repository.latest_success_run() or {}
    updated_after_value = updated_after
    if only_updated and not updated_after_value:
        updated_after_value = str(latest_success.get("started_at") or latest_success.get("finished_at") or "")
    records = repository.exportable_products(
        q=q,
        category_re=category_re,
        brand=brand,
        usercode=usercode,
        fullname=fullname,
        category_typeid=category_typeid,
        include_children=include_children,
        sort=sort,
        only_in_stock=only_in_stock,
        only_updated=only_updated,
        updated_after=updated_after_value,
    )
    export_products_xlsx(records, output_path)
    return FileResponse(
        output_path,
        filename=output_path.name,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@app.get("/metrics")
def metrics(request: Request) -> PlainTextResponse:
    repository, collector, _ = services(request)
    status = status_payload(request)
    last_run = status.get("last_run") or {}
    lines = [
        f"inventory_product_count {repository.product_count()}",
        f"inventory_last_collect_success {1 if last_run.get('status') in {'success', 'partial_success'} else 0}",
        f"inventory_collect_running {1 if collector.is_running() else 0}",
        f"inventory_last_collect_duration_seconds {last_run.get('duration_seconds') or 0}",
        f"inventory_request_failures_total {repository.request_failures_total()}",
    ]
    if status.get("last_collect_at"):
        lines.append(
            f"inventory_last_collect_timestamp {datetime.fromisoformat(status['last_collect_at']).timestamp():.0f}"
        )
    return PlainTextResponse("\n".join(lines) + "\n")
