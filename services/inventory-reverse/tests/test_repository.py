from pathlib import Path
import time

from inventory_reverse.repository import (
    DatabaseRepository,
    normalize_category_path,
    normalize_product_search_text,
    product_search_score,
    utc_now_iso,
)
from inventory_reverse.schemas import CategoryNode


def create_repository(tmp_path: Path) -> DatabaseRepository:
    repository = DatabaseRepository(tmp_path / "app.sqlite3")
    repository.init_db()
    return repository


def sample_product(now: str, **overrides) -> dict:
    payload = {
        "product_key": "p-1",
        "id": "1",
        "typeid": "t1",
        "ucode": 1,
        "usercode": "U-1",
        "fullname": "网球拍 A",
        "name": "A",
        "pname": "拍A",
        "namepy": "a",
        "standard": "L",
        "type": "",
        "area": "",
        "brandname": "Brand",
        "ptypeunit": "支",
        "unit1": "支",
        "barcode": "BAR-1",
        "fullbarcode": "FULL-1",
        "preprice": 100,
        "preprice2": 101,
        "preprice3": 102,
        "preprice4": 103,
        "preprice5": 104,
        "preprice6": 105,
        "preprice_6": 106,
        "preprice_7": 107,
        "preprice_8": 108,
        "preprice_9": 109,
        "preprice_10": 110,
        "minprice": 80,
        "recprice": 90,
        "recpricebase": 91,
        "costprice": 88,
        "dprecprice": 87,
        "grossprofit": 5.1,
        "retailprice": 120,
        "qty": 5,
        "qtyshow": 5,
        "lockqty": 0,
        "surpqty": 5,
        "saleqty": 1,
        "urate": 1,
        "pic_url": "",
        "isstop": 0,
        "isclass": 0,
        "sonnum": 0,
        "parid": "1",
        "partypeid": "t1",
        "leveal": "5",
        "comment": "",
        "ptypecomment": "备注",
        "modifiedtime_ms": 1781494567000,
        "modifiedtime_iso": "2026-06-14T07:36:07+00:00",
        "source_modifiedtime_ms": 1781494567000,
        "source_modifiedtime_iso": "2026-06-14T07:36:07+00:00",
        "raw_json": '{"item":"full"}',
        "matched_category_text": ["网球拍"],
        "matched_category_path": ["全部分类 / 网球拍"],
        "matched_category_typeids": ["t1"],
        "collected_at": now,
    }
    payload.update(overrides)
    return payload


def test_upsert_products_and_query(tmp_path: Path) -> None:
    repository = create_repository(tmp_path)
    now = utc_now_iso()
    stats = repository.upsert_products([sample_product(now)])
    assert stats["inserted_count"] == 1
    assert stats["updated_count"] == 0
    assert stats["unchanged_count"] == 0
    assert stats["seen_count"] == 1

    items, total = repository.list_products(q="网球拍", limit=10, offset=0)
    assert total == 1
    assert items[0]["matched_category_text"] == ["网球拍"]
    assert items[0]["costprice"] == 88
    assert items[0]["minprice"] == 80
    assert items[0]["raw_json"] == '{"item":"full"}'
    assert items[0]["source_modifiedtime_iso"] == "2026-06-14T07:36:07+00:00"
    assert items[0]["first_seen_at"]
    assert items[0]["last_seen_at"]
    assert items[0]["updated_at"]
    assert items[0]["raw_hash"]

    items, total = repository.list_products(q="网球拍  A", limit=10, offset=0)
    assert total == 1
    assert items[0]["fullname"] == "网球拍 A"


def test_product_search_normalizes_punctuation_and_ranks_token_votes(tmp_path: Path) -> None:
    repository = create_repository(tmp_path)
    now = utc_now_iso()
    repository.upsert_products([
        sample_product(
            now,
            product_key="yonex-1",
            id="yonex-1",
            fullname="YONEX 08 VCORE 100 260g-16*19宝石红",
            name="VCORE 100",
            usercode="08VCACR_338_G2",
        ),
        sample_product(
            now,
            product_key="boom-1",
            id="boom-1",
            fullname="HEAD 26款BOOM-MP 100/295g-16*19",
            name="BOOM MP",
            usercode="232406-2#-MP",
        ),
        sample_product(
            now,
            product_key="blade-98s",
            id="blade-98s",
            fullname="Wilson V10 BLADE 98S 295g 18*16",
            name="BLADE 98S",
            usercode="WR208011U2",
        ),
    ])

    punctuated, total = repository.list_products(
        q="YONEX,08.VCORE 100 260g 16*19宝石红",
        limit=10,
    )
    assert total >= 1
    assert punctuated[0]["id"] == "yonex-1"

    partial, total = repository.list_products(q="Head Boom 98s", limit=10)
    assert total == 1
    assert [item["id"] for item in partial] == ["boom-1"]


def test_product_search_score_prefers_complete_and_sku_matches() -> None:
    exact = product_search_score(
        "YONEX 08 VCORE 100 260g-16*19宝石红",
        "VCORE 100",
        "08VCACR_338_G2",
        "VCORE 100 08 YONEX 260g 16*19 宝石红",
    )
    partial = product_search_score(
        "YONEX VCORE 100 260g",
        "VCORE 100",
        "OTHER-SKU",
        "VCORE 100 08 YONEX 260g 16*19 宝石红",
    )
    sku = product_search_score("普通商品", "普通商品", "231015-2#", "231015-2#")

    assert normalize_product_search_text("ＹＯＮＥＸ，08.VCORE") == "yonex 08 vcore"
    assert exact > partial > 0
    assert sku > 0


def test_upsert_products_deduplicates_and_updates(tmp_path: Path) -> None:
    repository = create_repository(tmp_path)
    now = utc_now_iso()
    repository.upsert_products([sample_product(now)])
    time.sleep(0.01)
    stats = repository.upsert_products(
        [
            sample_product(
                now,
                qty=9,
                raw_json='{"item":"updated"}',
                matched_category_text=["网球拍", "wilson网球拍"],
                matched_category_path=["全部分类 / 网球拍 / 全部分类 / 网球拍", "全部分类 / Wilson / 网球拍"],
            )
        ]
    )
    assert stats["inserted_count"] == 0
    assert stats["updated_count"] == 1
    assert stats["unchanged_count"] == 0
    product = repository.get_product("p-1")
    assert product is not None
    assert product["qty"] == 9
    assert "wilson网球拍" in product["matched_category_text"]
    assert product["matched_category_path"][0] == "全部分类 / 网球拍"


def test_upsert_products_unchanged_only_updates_last_seen(tmp_path: Path) -> None:
    repository = create_repository(tmp_path)
    now = utc_now_iso()
    repository.upsert_products([sample_product(now)])
    first = repository.get_product("p-1")
    assert first is not None
    first_updated_at = first["updated_at"]
    first_last_seen_at = first["last_seen_at"]

    time.sleep(0.01)
    stats = repository.upsert_products([sample_product(now)])
    assert stats["inserted_count"] == 0
    assert stats["updated_count"] == 0
    assert stats["unchanged_count"] == 1
    assert stats["seen_count"] == 1

    second = repository.get_product("p-1")
    assert second is not None
    assert second["updated_at"] == first_updated_at
    assert second["last_seen_at"] != first_last_seen_at


def test_normalize_category_path_collapses_repeated_segments() -> None:
    assert normalize_category_path("全部分类 / 网球拍 / 全部分类 / 网球拍") == "全部分类 / 网球拍"
    assert normalize_category_path("全部分类 / Wilson / Wilson / 网球拍") == "全部分类 / Wilson / 网球拍"


def test_run_status_update(tmp_path: Path) -> None:
    repository = create_repository(tmp_path)
    run_id = repository.create_run("manual", "网球拍", 100)
    repository.update_run(
        run_id,
        stage="matching_nodes",
        matched_node_count=3,
        completed_node_count=1,
        current_node_text="网球拍",
        current_node_index=1,
    )
    repository.insert_run_node(
        run_id,
        type(
            "Node",
            (),
            {
                "node_key": "node-1",
                "text": "网球拍",
                "path": "全部商品 / 网球拍",
                "data_id": "1",
                "typeid": "T1",
                "page_id": "page1",
            },
        )(),
        status="pending",
    )
    repository.update_run_node(
        run_id,
        "node-1",
        status="running",
        page_count=1,
        success_page_count=1,
        failed_page_count=0,
        product_count=5,
    )
    page_id = repository.create_run_page(run_id, "node-1", "网球拍", "1", 0, 100, status="running", attempts=1)
    repository.update_run_page(page_id, status="success", item_count=5, returned_count=5, http_status=200)
    repository.finalize_run(
        run_id,
        "success",
        total_product_count=5,
        stage="success",
        inserted_count=2,
        updated_count=1,
        unchanged_count=2,
        seen_count=5,
    )
    run = repository.get_run(run_id)
    assert run is not None
    assert run["status"] == "success"
    assert run["stage"] == "success"
    assert run["matched_node_count"] == 3
    assert run["completed_node_count"] == 1
    assert run["total_product_count"] == 5
    assert run["unchanged_count"] == 2
    assert run["seen_count"] == 5
    assert run["nodes"][0]["status"] == "running"
    assert run["pages"][0]["status"] == "success"


def test_category_tree_counts_and_include_children_query(tmp_path: Path) -> None:
    repository = create_repository(tmp_path)
    repository.upsert_category_nodes(
        [
            CategoryNode(
                text="全部分类",
                data_id="root",
                typeid="00000",
                partypeid="-1",
                parid="0",
                fullname="全部分类",
                path="全部分类",
                leveal="0",
            ),
            CategoryNode(
                text="Wilson威尔胜",
                data_id="brand",
                typeid="00003",
                partypeid="00000",
                parid="root",
                fullname="Wilson威尔胜",
                path="全部分类 / Wilson威尔胜",
                leveal="1",
            ),
            CategoryNode(
                text="wilson网球拍",
                data_id="racket",
                typeid="0000300011",
                partypeid="00003",
                parid="brand",
                fullname="wilson网球拍",
                path="全部分类 / Wilson威尔胜 / wilson网球拍",
                leveal="2",
            ),
            CategoryNode(
                text="空节点",
                data_id="empty-node",
                typeid="0000300012",
                partypeid="00003",
                parid="brand",
                fullname="空节点",
                path="全部分类 / Wilson威尔胜 / 空节点",
                leveal="2",
            ),
        ]
    )
    now = utc_now_iso()
    repository.upsert_products(
        [
            sample_product(
                now,
                product_key="brand-product",
                id="2",
                typeid="00003",
                matched_category_text=["Wilson威尔胜"],
                matched_category_path=["全部分类 / Wilson威尔胜"],
                matched_category_typeids=["00003"],
            ),
            sample_product(
                now,
                product_key="leaf-product",
                id="3",
                typeid="0000300011",
                matched_category_text=["wilson网球拍"],
                matched_category_path=["全部分类 / Wilson威尔胜 / wilson网球拍"],
                matched_category_typeids=["0000300011"],
            ),
        ]
    )
    repository.recalculate_category_counts()

    brand = repository.get_category("brand")
    assert brand is not None
    assert brand["direct_product_count"] == 1
    assert brand["subtree_product_count"] == 2
    empty_node = repository.get_category("empty-node")
    assert empty_node is not None
    assert empty_node["direct_product_count"] == 0
    assert empty_node["subtree_product_count"] == 0

    tree = repository.category_tree()
    assert tree[0]["children"][0]["subtree_product_count"] == 2
    brand_children = {item["id"]: item for item in tree[0]["children"][0]["children"]}
    assert brand_children["empty-node"]["subtree_product_count"] == 0

    direct_items, direct_total = repository.list_products(category_typeid="00003", include_children=False, limit=50, offset=0)
    subtree_items, subtree_total = repository.list_products(category_typeid="00003", include_children=True, limit=50, offset=0)
    root_items, root_total = repository.list_products(category_typeid="00000", include_children=True, limit=50, offset=0)
    missing_items, missing_total = repository.list_products(category_typeid="missing", include_children=True, limit=50, offset=0)
    assert direct_total == 1
    assert direct_items[0]["product_key"] == "brand-product"
    assert subtree_total == 2
    assert {item["product_key"] for item in subtree_items} == {"brand-product", "leaf-product"}
    assert root_total == 2
    assert {item["product_key"] for item in root_items} == {"brand-product", "leaf-product"}
    assert missing_total == 0
    assert missing_items == []


def test_category_tree_counts_fallback_to_partypeid_and_search_keeps_ancestors(tmp_path: Path) -> None:
    repository = create_repository(tmp_path)
    repository.upsert_category_nodes(
        [
            CategoryNode(
                text="全部分类",
                data_id="root",
                typeid="00000",
                partypeid="-1",
                parid="0",
                fullname="全部分类",
                path="全部分类",
                leveal="0",
            ),
            CategoryNode(
                text="Wilson威尔胜",
                data_id="brand",
                typeid="00003",
                partypeid="00000",
                parid="root",
                fullname="Wilson威尔胜",
                path="全部分类 / Wilson威尔胜",
                leveal="1",
            ),
            CategoryNode(
                text="wilson网球拍",
                data_id="target",
                typeid="0000300011",
                partypeid="00003",
                parid="brand",
                fullname="wilson网球拍",
                path="全部分类 / Wilson威尔胜 / wilson网球拍",
                leveal="2",
            ),
            CategoryNode(
                text="CLASSIC V14 系列",
                data_id="leaf",
                typeid="00003000110000300118",
                partypeid="0000300011",
                parid="target",
                fullname="CLASSIC V14 系列",
                path="全部分类 / Wilson威尔胜 / wilson网球拍 / CLASSIC V14 系列",
                leveal="3",
            ),
        ]
    )
    repository.upsert_products(
        [
            sample_product(
                utc_now_iso(),
                product_key="leaf-only",
                id="leaf-only",
                typeid="0000300011000030011800001",
                partypeid="00003000110000300118",
                matched_category_typeids=[],
                matched_category_text=["wilson网球拍"],
                matched_category_path=["全部分类 / Wilson威尔胜 / wilson网球拍"],
            )
        ]
    )

    repository.recalculate_category_counts()

    leaf = repository.get_category("leaf")
    assert leaf is not None
    assert leaf["direct_product_count"] == 1
    target = repository.get_category("target")
    assert target is not None
    assert target["subtree_product_count"] == 1

    filtered = repository.category_tree(q="CLASSIC")
    assert filtered[0]["text"] == "全部分类"
    assert filtered[0]["children"][0]["text"] == "Wilson威尔胜"
    assert filtered[0]["children"][0]["children"][0]["text"] == "wilson网球拍"


def test_category_tree_configured_scope_prunes_unrelated_branches(tmp_path: Path) -> None:
    repository = create_repository(tmp_path)
    repository.upsert_category_nodes(
        [
            CategoryNode(
                text="全部分类",
                data_id="root",
                typeid="00000",
                partypeid="-1",
                parid="0",
                fullname="全部分类",
                path="全部分类",
                leveal="0",
            ),
            CategoryNode(
                text="Wilson威尔胜",
                data_id="brand",
                typeid="00003",
                partypeid="00000",
                parid="root",
                fullname="Wilson威尔胜",
                path="全部分类 / Wilson威尔胜",
                leveal="1",
            ),
            CategoryNode(
                text="wilson网球拍",
                data_id="target",
                typeid="0000300011",
                partypeid="00003",
                parid="brand",
                fullname="wilson网球拍",
                path="全部分类 / Wilson威尔胜 / wilson网球拍",
                leveal="2",
            ),
            CategoryNode(
                text="CLASSIC V14 系列",
                data_id="leaf",
                typeid="00003000110000300118",
                partypeid="0000300011",
                parid="target",
                fullname="CLASSIC V14 系列",
                path="全部分类 / Wilson威尔胜 / wilson网球拍 / CLASSIC V14 系列",
                leveal="3",
            ),
            CategoryNode(
                text="ASICS",
                data_id="other",
                typeid="00004",
                partypeid="00000",
                parid="root",
                fullname="ASICS",
                path="全部分类 / ASICS",
                leveal="1",
            ),
        ]
    )

    scoped = repository.category_tree(scope="configured", category_re="网球拍")
    assert scoped[0]["text"] == "全部分类"
    assert scoped[0]["children"][0]["text"] == "Wilson威尔胜"
    assert scoped[0]["children"][0]["children"][0]["text"] == "wilson网球拍"
    assert scoped[0]["children"][0]["children"][0]["children"][0]["text"] == "CLASSIC V14 系列"
    assert "ASICS" not in str(scoped)

    full = repository.category_tree(scope="all", category_re="网球拍")
    assert "ASICS" in str(full)


def test_exportable_products_pages_beyond_internal_limit(tmp_path: Path) -> None:
    repository = create_repository(tmp_path)
    now = utc_now_iso()
    for index in range(260):
        repository.upsert_products(
            [
                sample_product(
                    now,
                    product_key=f"product-{index}",
                    id=str(index),
                    usercode=f"U-{index}",
                    fullname=f"网球拍 {index}",
                )
            ]
        )
    exported = repository.exportable_products()
    assert len(exported) == 260
