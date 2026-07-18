from __future__ import annotations

from io import BytesIO

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from inventory_reverse.config import format_cn_datetime, format_percent
from inventory_reverse.schemas import CategoryNode


def seed_categories(client: TestClient) -> None:
    repository = client.app.state.repository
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
                text="ASICS",
                data_id="asics",
                typeid="00004",
                partypeid="00000",
                parid="root",
                fullname="ASICS",
                path="全部分类 / ASICS",
                leveal="1",
            ),
            CategoryNode(
                text="ASICS鞋",
                data_id="asics-shoes",
                typeid="0000400011",
                partypeid="00004",
                parid="asics",
                fullname="ASICS鞋",
                path="全部分类 / ASICS / ASICS鞋",
                leveal="2",
            ),
        ]
    )


def seed_products(client: TestClient, count: int = 80) -> None:
    repository = client.app.state.repository
    for index in range(count):
        repository.upsert_products(
            [
                {
                    "product_key": f"p-{index}",
                    "id": str(index),
                    "typeid": "0000300011",
                    "usercode": f"U-{index}",
                    "fullname": f"网球拍 {index}",
                    "qty": index,
                    "grossprofit": 5.49,
                    "raw_json": "{}",
                    "matched_category_text": ["wilson网球拍"],
                    "matched_category_path": ["全部分类 / Wilson威尔胜 / wilson网球拍"],
                    "matched_category_typeids": ["0000300011"],
                    "collected_at": "2026-06-29T00:00:00+00:00",
                }
            ]
        )


def seed_run_and_log(client: TestClient) -> tuple[int, int]:
    repository = client.app.state.repository
    run_id = repository.create_run("manual", "网球拍", 100)
    repository.finalize_run(run_id, "success", stage="success", total_product_count=12)
    repository.log_request(
        method="GET",
        url="https://example.com/failed",
        success=False,
        retry_count=1,
        phase="failed_phase",
        status_code=500,
        error_summary="failed",
    )
    log_id = repository.recent_request_logs(limit=1)[0]["id"]
    return run_id, log_id


def test_api_status_returns_progress_fields(client: TestClient) -> None:
    response = client.get("/api/status")
    assert response.status_code == 200
    payload = response.json()
    assert "progress" in payload
    assert "stage" in payload["progress"]
    assert "matched_node_count" in payload["progress"]
    assert "unchanged_count" in payload["progress"]
    assert "seen_count" in payload["progress"]
    assert "data_freshness_seconds" in payload
    assert "last_collect_at_display" in payload
    assert "next_run_at_display" in payload


def test_api_auth_test_success(client: TestClient, monkeypatch) -> None:
    def fake_test_login(run_id=None):
        return {
            "success": True,
            "last_login_at": "2026-01-01T00:00:00+00:00",
            "masked_session_id": "abc***xyz",
            "message": "登录验证成功",
        }

    monkeypatch.setattr(client.app.state.auth_service, "test_login", fake_test_login)
    response = client.post("/api/auth/test")
    assert response.status_code == 200
    assert response.json()["success"] is True


def test_api_auth_test_failed(client: TestClient, monkeypatch) -> None:
    def fake_test_login(run_id=None):
        raise RuntimeError("ngpLogin failed: bad credentials")

    monkeypatch.setattr(client.app.state.auth_service, "test_login", fake_test_login)
    response = client.post("/api/auth/test")
    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is False
    assert "ngpLogin failed" in payload["error_message"]


def test_settings_save_does_not_echo_password(client: TestClient, monkeypatch) -> None:
    def fake_relogin(run_id=None):
        client.app.state.repository.save_auth_status(
            success=True,
            masked_session_id="abc***xyz",
            error_message="",
        )
        return object()

    monkeypatch.setattr(client.app.state.auth_service, "relogin", fake_relogin)
    response = client.post(
        "/settings",
        data={
            "company_name": "武汉锐度体育",
            "username_plain": "时光里店长",
            "password_plain": "super-secret",
            "category_re": "网球拍",
            "interval_minutes": "60",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "super-secret" not in response.text
    assert 'data-initial-drawer-url="/partials/settings"' in response.text


def test_api_logs_only_failed_filter(client: TestClient) -> None:
    repository = client.app.state.repository
    repository.log_request(
        method="GET",
        url="https://example.com/success",
        success=True,
        retry_count=0,
        phase="success_phase",
        status_code=200,
    )
    repository.log_request(
        method="GET",
        url="https://example.com/failed",
        success=False,
        retry_count=1,
        phase="failed_phase",
        status_code=500,
        error_summary="failed",
    )

    response = client.get("/api/logs?only_failed=1")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    assert len(payload["items"]) == 1
    assert payload["items"][0]["phase"] == "failed_phase"


def test_api_products_pagination(client: TestClient) -> None:
    seed_categories(client)
    seed_products(client, count=80)
    client.app.state.repository.recalculate_category_counts()

    first_page = client.get("/api/products?limit=50&offset=0")
    second_page = client.get("/api/products?limit=50&offset=50")
    assert first_page.status_code == 200
    assert second_page.status_code == 200
    first_payload = first_page.json()
    second_payload = second_page.json()
    assert first_payload["total"] == 80
    assert first_payload["limit"] == 50
    assert first_payload["offset"] == 0
    assert first_payload["price_display"]["field"] == "preprice"
    assert first_payload["price_display"]["label"] == "批发价格"
    assert first_payload["field_labels"]["preprice"] == "批发价格"
    assert first_payload["field_labels"]["preprice2"] == "最低卖价"
    assert first_payload["current_page"] == 1
    assert first_payload["total_pages"] == 2
    assert len(first_payload["items"]) == 50
    assert second_payload["offset"] == 50
    assert second_payload["current_page"] == 2
    assert second_payload["total_pages"] == 2
    assert len(second_payload["items"]) == 30
    assert first_payload["items"][0]["updated_at_display"]


def test_format_cn_datetime_converts_utc_to_china_time() -> None:
    assert format_cn_datetime("2026-06-29T18:34:42.237309+00:00") == "2026-06-30 02:34:42"
    assert format_cn_datetime(None) == "-"
    assert format_cn_datetime("") == "-"


def test_api_products_invalid_pagination_is_sanitized(client: TestClient) -> None:
    response = client.get("/api/products?limit=abc&offset=-1")
    assert response.status_code == 200
    payload = response.json()
    assert payload["limit"] == 50
    assert payload["offset"] == 0
    assert payload["current_page"] == 1
    assert payload["total_pages"] == 1


def test_api_products_support_category_tree_filter(client: TestClient) -> None:
    seed_categories(client)
    repository = client.app.state.repository
    repository.upsert_products(
        [
            {
                "product_key": "brand-product",
                "id": "1",
                "typeid": "00003",
                "usercode": "B-1",
                "fullname": "Wilson 配件",
                "qty": 1,
                "raw_json": "{}",
                "matched_category_text": ["Wilson威尔胜"],
                "matched_category_path": ["全部分类 / Wilson威尔胜"],
                "matched_category_typeids": ["00003"],
                "collected_at": "2026-06-29T00:00:00+00:00",
            },
            {
                "product_key": "leaf-product",
                "id": "2",
                "typeid": "0000300011",
                "usercode": "L-1",
                "fullname": "wilson网球拍",
                "qty": 2,
                "raw_json": "{}",
                "matched_category_text": ["wilson网球拍"],
                "matched_category_path": ["全部分类 / Wilson威尔胜 / wilson网球拍"],
                "matched_category_typeids": ["0000300011"],
                "collected_at": "2026-06-29T00:00:00+00:00",
            },
        ]
    )
    repository.recalculate_category_counts()

    response = client.get("/api/products?category_typeid=00003&include_children=1&limit=50&offset=0")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 2


def test_api_products_root_category_and_missing_category_do_not_500(client: TestClient) -> None:
    seed_categories(client)
    seed_products(client, count=3)
    repository = client.app.state.repository
    repository.recalculate_category_counts()

    root_response = client.get("/api/products?category_typeid=00000&include_children=true&limit=50&offset=0")
    missing_response = client.get("/api/products?category_typeid=missing&include_children=true&limit=50&offset=0")

    assert root_response.status_code == 200
    root_payload = root_response.json()
    assert root_payload["total"] == 3
    assert root_payload["limit"] == 50
    assert root_payload["offset"] == 0
    assert root_payload["current_page"] == 1
    assert root_payload["total_pages"] == 1

    assert missing_response.status_code == 200
    missing_payload = missing_response.json()
    assert missing_payload["total"] == 0
    assert missing_payload["items"] == []


def test_api_products_defaults_to_root_scope_without_subcategory(client: TestClient) -> None:
    seed_categories(client)
    seed_products(client, count=3)
    client.app.state.repository.recalculate_category_counts()

    response = client.get("/api/products?limit=50&offset=0")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 3
    assert payload["items"]


def test_export_products_csv_and_xlsx(client: TestClient) -> None:
    seed_categories(client)
    seed_products(client, count=3)
    client.app.state.repository.recalculate_category_counts()

    csv_response = client.get("/api/export/products.csv?category_typeid=00000&include_children=true")
    xlsx_response = client.get("/api/export/products.xlsx?category_typeid=00000&include_children=true")

    assert csv_response.status_code == 200
    assert xlsx_response.status_code == 200
    assert ".csv" in csv_response.headers["content-disposition"]
    assert ".xlsx" in xlsx_response.headers["content-disposition"]
    assert "text/csv" in csv_response.headers["content-type"]
    assert "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" in xlsx_response.headers["content-type"]

    csv_text = csv_response.content.decode("utf-8-sig")
    assert "商品编号" in csv_text
    assert "商品名称" in csv_text
    assert "批发价格" in csv_text
    assert "最低卖价" in csv_text
    assert "毛利率" in csv_text
    assert "+00:00" not in csv_text

    workbook = load_workbook(BytesIO(xlsx_response.content))
    sheet = workbook.active
    headers = [cell.value for cell in sheet[1]]
    assert "商品编号" in headers
    assert "批发价格" in headers


def test_export_products_csv_and_xlsx_without_category_param(client: TestClient) -> None:
    seed_categories(client)
    seed_products(client, count=3)
    client.app.state.repository.recalculate_category_counts()

    csv_response = client.get("/api/export/products.csv")
    xlsx_response = client.get("/api/export/products.xlsx")

    assert csv_response.status_code == 200
    assert xlsx_response.status_code == 200


def test_api_products_only_updated_filter_and_state_fields(client: TestClient) -> None:
    seed_categories(client)
    seed_products(client, count=3)
    repository = client.app.state.repository
    repository.recalculate_category_counts()
    run_id = repository.create_run("manual", "网球拍", 100)
    repository.finalize_run(run_id, "success", stage="success", total_product_count=3)
    repository.upsert_products(
        [
            {
                "product_key": "p-0",
                "id": "0",
                "typeid": "0000300011",
                "usercode": "U-0",
                "fullname": "网球拍 0 updated",
                "qty": 9,
                "grossprofit": 5.49,
                "raw_json": "{}",
                "matched_category_text": ["wilson网球拍"],
                "matched_category_path": ["全部分类 / Wilson威尔胜 / wilson网球拍"],
                "matched_category_typeids": ["0000300011"],
                "collected_at": "2026-06-29T00:00:00+00:00",
            }
        ]
    )

    response = client.get("/api/products?only_updated=true&limit=50&offset=0")
    assert response.status_code == 200
    payload = response.json()
    assert payload["only_updated"] is True
    assert payload["total"] == 1
    assert payload["items"][0]["is_recently_updated"] is True
    assert payload["items"][0]["data_state"] == "updated"

    full_response = client.get("/api/products?limit=50&offset=0")
    assert full_response.status_code == 200
    full_payload = full_response.json()
    assert any(item["data_state"] == "updated" for item in full_payload["items"])
    assert any(item["data_state"] == "old" for item in full_payload["items"])


def test_export_products_support_only_updated_filter(client: TestClient) -> None:
    seed_categories(client)
    seed_products(client, count=2)
    repository = client.app.state.repository
    repository.recalculate_category_counts()
    run_id = repository.create_run("manual", "网球拍", 100)
    repository.finalize_run(run_id, "success", stage="success", total_product_count=2)
    repository.upsert_products(
        [
            {
                "product_key": "p-1",
                "id": "1",
                "typeid": "0000300011",
                "usercode": "U-1",
                "fullname": "网球拍 1 updated",
                "qty": 11,
                "grossprofit": 6.18,
                "raw_json": "{}",
                "matched_category_text": ["wilson网球拍"],
                "matched_category_path": ["全部分类 / Wilson威尔胜 / wilson网球拍"],
                "matched_category_typeids": ["0000300011"],
                "collected_at": "2026-06-29T00:00:00+00:00",
            }
        ]
    )

    csv_response = client.get("/api/export/products.csv?only_updated=true")
    xlsx_response = client.get("/api/export/products.xlsx?only_updated=true")
    assert csv_response.status_code == 200
    assert xlsx_response.status_code == 200


def test_api_categories_tree_returns_counts(client: TestClient) -> None:
    seed_categories(client)
    seed_products(client, count=2)
    repository = client.app.state.repository
    repository.recalculate_category_counts()

    response = client.get("/api/categories/tree")
    assert response.status_code == 200
    payload = response.json()
    assert payload["scope"] == "configured"
    assert payload["configured_category_re"] == "网球拍"
    assert payload["total"] == 3
    assert payload["items"][0]["subtree_product_count"] >= 2
    assert payload["items"][0]["children"][0]["children"][0]["direct_product_count"] >= 2
    assert "ASICS" not in str(payload["items"])


def test_api_categories_tree_scope_all_returns_full_tree(client: TestClient) -> None:
    seed_categories(client)
    response = client.get("/api/categories/tree?scope=all")
    assert response.status_code == 200
    payload = response.json()
    assert payload["scope"] == "all"
    assert payload["all_total"] == 5
    assert "ASICS" in str(payload["items"])


def test_api_categories_tree_search_keeps_ancestor_chain(client: TestClient) -> None:
    seed_categories(client)
    response = client.get("/api/categories/tree?q=wilson网球拍")
    assert response.status_code == 200
    payload = response.json()
    assert payload["items"][0]["text"] == "全部分类"
    assert payload["items"][0]["children"][0]["text"] == "Wilson威尔胜"
    assert payload["items"][0]["children"][0]["children"][0]["text"] == "wilson网球拍"


def test_partial_routes_render(client: TestClient) -> None:
    seed_categories(client)
    seed_products(client, count=1)
    client.app.state.repository.save_settings(
        {
            "price_column_mapping_json": (
                '{"preprice":"Åú·¢¼Û¸ñ","preprice2":"×îµÍÂô¼Û","preprice4":"´úÀí¼Û¸ñ"}'
            ),
            "primary_price_label": "Åú·¢¼Û¸ñ",
        }
    )
    run_id, log_id = seed_run_and_log(client)

    settings_response = client.get("/partials/settings")
    assert settings_response.status_code == 200
    assert "测试登录" in settings_response.text
    product_response = client.get("/partials/products/p-0")
    assert product_response.status_code == 200
    assert "首次采集" in product_response.text
    assert "最近看到" in product_response.text
    assert "本地更新时间" in product_response.text
    assert "业务修改时间" in product_response.text
    assert "批发价格" in product_response.text
    assert "最低卖价" in product_response.text
    assert "代理价格" in product_response.text
    assert "最近折后进价" in product_response.text
    assert "5.49%" in product_response.text
    assert "Å" not in product_response.text
    assert "Ã" not in product_response.text
    assert "Â" not in product_response.text
    assert "�" not in product_response.text
    assert "全部分类 / Wilson" not in product_response.text
    assert "Wilson威尔胜 / wilson网球拍" in product_response.text
    assert "+00:00" not in product_response.text
    assert "T00:" not in product_response.text
    assert "product-detail" in product_response.text
    assert "product-summary-strip" in product_response.text
    assert "price-matrix" in product_response.text
    assert "price-primary-grid" in product_response.text
    assert "price-secondary-grid" in product_response.text
    assert "raw-json-panel" in product_response.text
    assert client.get(f"/partials/runs/{run_id}").status_code == 200
    assert client.get(f"/partials/logs/{log_id}").status_code == 200
    assert client.get("/partials/categories/racket").status_code == 200


def test_partial_routes_missing_record_do_not_500(client: TestClient) -> None:
    assert client.get("/partials/products/missing").status_code == 404
    assert client.get("/partials/runs/9999").status_code == 404
    assert client.get("/partials/logs/9999").status_code == 404


def test_format_percent_appends_unit() -> None:
    assert format_percent(5.49) == "5.49%"
    assert format_percent(0) == "0.00%"
    assert format_percent(None) == "-"
