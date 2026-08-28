from __future__ import annotations

import importlib
import json
from pathlib import Path

from fastapi.testclient import TestClient

from inventory_reverse.collector import InventoryCollector
from inventory_reverse.parsers import build_legacy_product_query_payload, collect_category_nodes
from inventory_reverse.repository import DatabaseRepository, utc_now_iso


FIXTURE_PATH = Path(__file__).parent / "fixtures" / "category_tree_unclassified.json"


class DummyAuthService:
    def relogin(self, run_id=None):
        return {"ok": True}


class DummyHttpClient:
    pass


def load_production_category_tree() -> list[object]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def seed_legacy_unclassified_category(repository: DatabaseRepository) -> None:
    nodes = collect_category_nodes(load_production_category_tree(), page_id="10344046")
    repository.upsert_category_nodes(nodes)
    with repository.connect() as connection:
        connection.execute(
            "UPDATE category_nodes SET node_id=data_id, parent_node_id=parid"
        )
        connection.commit()


def test_production_unclassified_node_keeps_source_fields_and_uses_tree_identifiers() -> None:
    nodes = collect_category_nodes(load_production_category_tree(), page_id="10344046")
    unclassified = next(node for node in nodes if node.typeid == "-2")
    racket = next(node for node in nodes if node.typeid == "000010001")

    assert unclassified.data_id == "0"
    assert unclassified.parid == "0"
    assert unclassified.typeid == "-2"
    assert unclassified.is_uncategorized is True
    assert unclassified.is_virtual_root is True
    assert unclassified.is_tree_root is True
    assert unclassified.node_id == "tree:0"
    assert unclassified.parent_node_id == ""
    assert racket.node_id == "tree:101"
    assert racket.parent_node_id == "tree:100"

    legacy_payload = build_legacy_product_query_payload(racket)
    assert legacy_payload["queryParams"]["parid"] == "101"
    assert legacy_payload["queryParams"]["parTypeId"] == "000010001"


def test_all_categories_request_root_remains_distinct_from_unclassified_source_node(tmp_path: Path) -> None:
    repository = DatabaseRepository(tmp_path / "app.sqlite3")
    repository.init_db()
    collector = InventoryCollector(repository, DummyAuthService(), DummyHttpClient())

    request_root = json.loads(collector._build_price_manage_open_params())

    assert request_root["id"] == "0"
    assert request_root["typeid"] == "00000"
    assert request_root["fullname"] == "全部分类"


def test_legacy_unclassified_tree_is_migrated_before_category_counts(tmp_path: Path) -> None:
    repository = DatabaseRepository(tmp_path / "app.sqlite3")
    repository.init_db()
    seed_legacy_unclassified_category(repository)
    repository.save_settings({"company_name": "保留的店铺设置"})
    run_id = repository.create_run("manual", "网球拍", 100)
    repository.upsert_products(
        [
            {
                "product_key": "racket-1",
                "id": "racket-1",
                "typeid": "000010001",
                "partypeid": "00001",
                "fullname": "测试网球拍",
                "raw_json": "{}",
                "matched_category_text": ["网球拍"],
                "matched_category_path": ["运动器材 / 网球拍"],
                "matched_category_typeids": ["000010001"],
                "collected_at": utc_now_iso(),
            }
        ]
    )

    repository.init_db()
    repository.recalculate_category_counts()

    unclassified = repository.get_category("0")
    sports = repository.get_category("100")
    racket = repository.get_category("101")
    assert unclassified is not None
    assert sports is not None
    assert racket is not None
    assert unclassified["data_id"] == "0"
    assert unclassified["parid"] == "0"
    assert unclassified["typeid"] == "-2"
    assert unclassified["node_id"] == "tree:0"
    assert unclassified["parent_node_id"] == ""
    assert sports["subtree_product_count"] == 1
    assert racket["direct_product_count"] == 1
    assert repository.get_settings()["company_name"] == "保留的店铺设置"
    assert repository.get_run(run_id) is not None

    roots = {node["text"]: node for node in repository.category_tree(scope="all")}
    assert roots["未分类"]["children"] == []
    assert roots["运动器材"]["children"][0]["text"] == "网球拍"


def test_app_lifespan_recalculates_legacy_unclassified_tree_without_recursion(
    tmp_path: Path,
    monkeypatch,
) -> None:
    db_path = tmp_path / "app.sqlite3"
    repository = DatabaseRepository(db_path)
    repository.init_db()
    seed_legacy_unclassified_category(repository)

    monkeypatch.setenv("INVENTORY_DB_PATH", str(db_path))
    monkeypatch.setenv("INVENTORY_EXPORT_DIR", str(tmp_path / "exports"))
    app_module = importlib.import_module("inventory_reverse.app")
    app_module = importlib.reload(app_module)

    with TestClient(app_module.app) as client:
        response = client.get("/api/categories/tree?scope=all")

    assert response.status_code == 200
    assert response.json()["all_total"] == 3
