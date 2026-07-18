from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

import uvicorn

from inventory_reverse.auth import AuthService
from inventory_reverse.collector import InventoryCollector
from inventory_reverse.config import DEFAULT_PAGE_SIZE, get_paths
from inventory_reverse.exporters import export_products_csv, export_products_xlsx, make_export_path
from inventory_reverse.http_client import RetryingHttpClient
from inventory_reverse.repository import DatabaseRepository


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_help()
        return 0
    return int(handler(args) or 0)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="inventory-reverse",
        description="网店商品库存采集与查询服务 CLI",
    )
    subparsers = parser.add_subparsers(dest="command")

    serve = subparsers.add_parser("serve", help="启动 FastAPI 服务")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=18080)
    serve.add_argument("--reload", action="store_true")
    serve.set_defaults(handler=handle_serve)

    collect_once = subparsers.add_parser("collect-once", help="执行一次真实采集")
    add_collect_arguments(collect_once, allow_limit_nodes=False)
    collect_once.set_defaults(handler=handle_collect_once)

    smoke = subparsers.add_parser("smoke", help="执行显式开启的最小真实网络 smoke")
    add_collect_arguments(smoke, allow_limit_nodes=True)
    smoke.set_defaults(handler=handle_smoke)

    export_csv = subparsers.add_parser("export-csv", help="导出商品 CSV")
    add_export_arguments(export_csv)
    export_csv.set_defaults(handler=handle_export_csv)

    export_xlsx = subparsers.add_parser("export-xlsx", help="导出商品 XLSX")
    add_export_arguments(export_xlsx)
    export_xlsx.set_defaults(handler=handle_export_xlsx)

    init_db = subparsers.add_parser("init-db", help="初始化 SQLite 数据库")
    init_db.set_defaults(handler=handle_init_db)

    rebuild_counts = subparsers.add_parser("rebuild-category-counts", help="重算分类树商品数量")
    rebuild_counts.set_defaults(handler=handle_rebuild_category_counts)
    return parser


def add_collect_arguments(parser: argparse.ArgumentParser, *, allow_limit_nodes: bool) -> None:
    parser.add_argument("--category-re", default=None)
    parser.add_argument("--page-size", type=int, default=DEFAULT_PAGE_SIZE)
    if allow_limit_nodes:
        parser.add_argument("--limit-nodes", type=int, default=None)


def add_export_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--q", default="")
    parser.add_argument("--category-re", default="")
    parser.add_argument("--brand", default="")
    parser.add_argument("--usercode", default="")
    parser.add_argument("--fullname", default="")
    parser.add_argument("--sort", default="-collected_at")
    parser.add_argument("--only-in-stock", action="store_true")
    parser.add_argument("--updated-after", default="")
    parser.add_argument("--output", default="")


def build_runtime() -> tuple[DatabaseRepository, InventoryCollector]:
    paths = get_paths()
    repository = DatabaseRepository(paths.db_path)
    repository.init_db()
    auth_service = AuthService(repository)
    http_client = RetryingHttpClient(auth_service, repository)
    collector = InventoryCollector(repository, auth_service, http_client)
    return repository, collector


def handle_serve(args: argparse.Namespace) -> int:
    uvicorn.run("inventory_reverse.app:app", host=args.host, port=args.port, reload=args.reload)
    return 0


def handle_collect_once(args: argparse.Namespace) -> int:
    _, collector = build_runtime()
    run = collector.collect_from_settings(
        trigger_source="cli",
        category_re=args.category_re,
        page_size=args.page_size,
    )
    print(f"run_id={run['id']} status={run['status']}")
    return 0


def handle_smoke(args: argparse.Namespace) -> int:
    if os.getenv("RUN_REAL_SMOKE") != "1":
        raise SystemExit("RUN_REAL_SMOKE != 1，拒绝执行真实网络 smoke")
    _, collector = build_runtime()
    run = collector.collect_from_settings(
        trigger_source="smoke",
        category_re=args.category_re,
        page_size=args.page_size,
        limit_nodes=args.limit_nodes,
    )
    print(f"run_id={run['id']} status={run['status']}")
    return 0


def handle_export_csv(args: argparse.Namespace) -> int:
    repository, _ = build_runtime()
    output = resolve_output_path(args.output, "csv")
    records = repository.exportable_products(**export_filters_from_args(args))
    export_products_csv(records, output)
    print(output)
    return 0


def handle_export_xlsx(args: argparse.Namespace) -> int:
    repository, _ = build_runtime()
    output = resolve_output_path(args.output, "xlsx")
    records = repository.exportable_products(**export_filters_from_args(args))
    export_products_xlsx(records, output)
    print(output)
    return 0


def handle_init_db(_: argparse.Namespace) -> int:
    repository, _ = build_runtime()
    print(repository.db_path)
    return 0


def handle_rebuild_category_counts(_: argparse.Namespace) -> int:
    repository, _ = build_runtime()
    repository.recalculate_category_counts()
    print("category counts rebuilt")
    return 0


def export_filters_from_args(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "q": args.q,
        "category_re": args.category_re,
        "brand": args.brand,
        "usercode": args.usercode,
        "fullname": args.fullname,
        "sort": args.sort,
        "only_in_stock": args.only_in_stock,
        "updated_after": args.updated_after,
    }


def resolve_output_path(output: str, suffix: str) -> Path:
    paths = get_paths()
    if output:
        resolved = Path(output).expanduser().resolve()
        resolved.parent.mkdir(parents=True, exist_ok=True)
        return resolved
    generated = make_export_path(paths.exports_dir, suffix)
    generated.parent.mkdir(parents=True, exist_ok=True)
    return generated
