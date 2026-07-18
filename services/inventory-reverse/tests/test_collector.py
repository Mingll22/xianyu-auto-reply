from __future__ import annotations

from pathlib import Path

from inventory_reverse.collector import InventoryCollector
from inventory_reverse.repository import DatabaseRepository
from inventory_reverse.schemas import CategoryNode


class DummyAuthService:
    def relogin(self, run_id=None):
        return {"ok": True}


class DummyHttpClient:
    pass


def create_repository(tmp_path: Path) -> DatabaseRepository:
    repository = DatabaseRepository(tmp_path / "app.sqlite3")
    repository.init_db()
    repository.save_settings(
        {
            "company_name": "武汉锐度体育",
            "username_plain": "tester",
            "password_plain": "masked-secret",
            "category_re": "网球拍",
            "interval_minutes": 60,
        }
    )
    return repository


def test_collect_once_ignores_limit_nodes_and_dedupes_parent_child(tmp_path: Path) -> None:
    repository = create_repository(tmp_path)
    collector = InventoryCollector(repository, DummyAuthService(), DummyHttpClient())
    parent = CategoryNode(
        text="wilson网球拍",
        data_id="parent",
        typeid="0000300011",
        partypeid="00003",
        parid="brand",
        fullname="wilson网球拍",
        path="全部分类 / Wilson威尔胜 / wilson网球拍",
        leveal="2",
        page_id="10344046",
    )
    child = CategoryNode(
        text="CLASSIC V14 系列",
        data_id="child",
        typeid="00003000110000300118",
        partypeid="0000300011",
        parid="parent",
        fullname="CLASSIC V14 系列",
        path="全部分类 / Wilson威尔胜 / wilson网球拍 / CLASSIC V14 系列",
        leveal="3",
        page_id="10344046",
    )
    processed: list[str] = []

    collector.filter_categories = lambda category_re, run_id=None: [parent, child]  # type: ignore[method-assign]

    def fake_collect_products_for_node(*, run_id, node, node_index, page_size):
        processed.append(node.text)
        return {
            "requested_pages": 1,
            "success_pages": 1,
            "failed_pages": 0,
            "inserted_count": 1,
            "updated_count": 0,
            "unchanged_count": 0,
            "seen_count": 1,
            "total_products": 1,
            "error_message": "",
        }

    collector.collect_products_for_node = fake_collect_products_for_node  # type: ignore[method-assign]

    run = collector.collect(trigger_source="cli", category_re="网球拍", page_size=100, limit_nodes=1)
    assert run["matched_node_count"] == 1
    assert processed == ["wilson网球拍"]


def test_smoke_still_respects_limit_nodes(tmp_path: Path) -> None:
    repository = create_repository(tmp_path)
    collector = InventoryCollector(repository, DummyAuthService(), DummyHttpClient())
    first = CategoryNode(
        text="wilson网球拍",
        data_id="parent-1",
        typeid="0000300011",
        partypeid="00003",
        parid="brand",
        fullname="wilson网球拍",
        path="全部分类 / Wilson威尔胜 / wilson网球拍",
        leveal="2",
        page_id="10344046",
    )
    second = CategoryNode(
        text="Head网球拍",
        data_id="parent-2",
        typeid="0000400011",
        partypeid="00004",
        parid="brand-2",
        fullname="Head网球拍",
        path="全部分类 / Head海德 / Head网球拍",
        leveal="2",
        page_id="10344046",
    )
    processed: list[str] = []

    collector.filter_categories = lambda category_re, run_id=None: [first, second]  # type: ignore[method-assign]

    def fake_collect_products_for_node(*, run_id, node, node_index, page_size):
        processed.append(node.text)
        return {
            "requested_pages": 1,
            "success_pages": 1,
            "failed_pages": 0,
            "inserted_count": 1,
            "updated_count": 0,
            "unchanged_count": 0,
            "seen_count": 1,
            "total_products": 1,
            "error_message": "",
        }

    collector.collect_products_for_node = fake_collect_products_for_node  # type: ignore[method-assign]

    run = collector.collect(trigger_source="smoke", category_re="网球拍", page_size=100, limit_nodes=1)
    assert run["matched_node_count"] == 1
    assert processed == ["wilson网球拍"]
