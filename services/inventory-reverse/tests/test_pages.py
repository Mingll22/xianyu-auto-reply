from fastapi.testclient import TestClient


def test_dashboard_page_renders(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "工作台" in response.text
    assert "网店库存" in response.text
    assert "网店库存中控台" not in response.text
    assert "采集进度" in response.text
    assert 'id="toast-root"' in response.text
    assert "测试登录" not in response.text


def test_settings_redirects_to_workspace_drawer(client: TestClient) -> None:
    response = client.get("/settings", follow_redirects=True)
    assert response.status_code == 200
    assert 'data-initial-drawer-url="/partials/settings"' in response.text
    assert 'data-page="workspace"' in response.text


def test_products_page_renders(client: TestClient) -> None:
    response = client.get("/products")
    assert response.status_code == 200
    assert "分类树" in response.text
    assert "商品库" in response.text
    assert "data-category-panel" in response.text
    assert "products-panel--flat" in response.text
    assert "products-board" in response.text
    assert "filter-pill" in response.text
    assert "只看更新" in response.text
    assert '<div class="toolbar-stat" data-products-summary>全部商品 · 商品 - · 当前 -</div>' in response.text
    assert '<div class="toolbar-path" data-category-summary>' not in response.text
    assert "<colgroup>" in response.text
    assert "批发价格" in response.text
    assert "最低卖价" in response.text
    assert "导出 ▾" in response.text
    assert "导出 CSV" not in response.text
    assert "导出 Excel" not in response.text
    assert "首页" not in response.text
    assert "尾页" not in response.text
    assert "is-current" not in response.text
    assert 'class="product-row product-row-head"' in response.text
    assert response.text.index('data-filter-submit') < response.text.index('data-limit-select')
    assert response.text.index('data-limit-select') < response.text.index('data-only-in-stock')
    assert response.text.index('data-only-in-stock') < response.text.index('data-only-updated')
    assert response.text.index('data-only-updated') < response.text.index('data-export-dropdown')
    for class_name in [
        "cell-code",
        "cell-name",
        "cell-category",
        "cell-unit",
        "cell-qty",
        "cell-price",
        "cell-min-price",
        "cell-cost",
        "cell-margin",
        "cell-time",
        "cell-action",
    ]:
        assert class_name in response.text
    assert '<th class="cell cell-time">更新时间</th>' in response.text
    assert '<th class="cell cell-action">详情</th>' in response.text
    assert "全部分类 / Wilson" not in response.text


def test_products_page_next_offset_renders(client: TestClient) -> None:
    response = client.get("/products?offset=50&limit=50")
    assert response.status_code == 200
    assert "products-page-config" in response.text
    assert '"category_typeid": "00000"' in response.text


def test_products_page_invalid_pagination_does_not_500(client: TestClient) -> None:
    response = client.get("/products?offset=-1&limit=abc")
    assert response.status_code == 200


def test_runs_page_renders(client: TestClient) -> None:
    response = client.get("/runs")
    assert response.status_code == 200
    assert "运行记录" in response.text


def test_logs_page_renders(client: TestClient) -> None:
    response = client.get("/logs")
    assert response.status_code == 200
    assert "请求日志" in response.text


def test_static_assets_load(client: TestClient) -> None:
    css_response = client.get("/static/app.css")
    js_response = client.get("/static/app.js")
    assert css_response.status_code == 200
    assert js_response.status_code == 200
    assert "showToast" in js_response.text
    assert "apiFetch" in js_response.text
    assert "formatCnDateTime" in js_response.text
    assert "data-products-root" in js_response.text
    assert "data-product-page" in js_response.text
    assert "上一页" in js_response.text
    assert "下一页" in js_response.text
    assert "is-current" in js_response.text
    assert "data-export-download" in js_response.text
    assert "download role=\"menuitem\"" in js_response.text
    assert "apiFetch(\"/api/export" not in js_response.text
    assert "closest(\"[data-products-page]\")" not in js_response.text
    assert "data-only-updated" in js_response.text
    assert "renderProductSubtitle" in js_response.text
    assert 'escapeHtml(item.standard || "-")' not in js_response.text
    assert 'data-state-badge is-${escapeHtml(dataState)}' not in js_response.text
    assert '${dataState === "updated" ? "更新" : "旧"}' not in js_response.text
    assert "updateToolbarSummary" in js_response.text
    assert "product-row product-row-head" in js_response.text
    assert "cell cell-code" in js_response.text
    assert ".product-table th.cell-time," in css_response.text
    assert ".product-table td.cell-time," in css_response.text
    assert ".product-table th.cell-action," in css_response.text
    assert ".product-table td.cell-action" in css_response.text
    assert ".product-table th.cell-price," in css_response.text
    assert ".product-table td.cell-price," in css_response.text
    assert ".pagination-btn.is-current" in css_response.text
    assert ".filter-pill" in css_response.text
    assert ".data-state-badge.is-updated" in css_response.text
    assert 'class="cell cell-time"' in js_response.text
    assert 'class="cell cell-action"' in js_response.text
    assert "data-export-trigger" in js_response.text
    assert ".status-chip" in css_response.text
    assert ".toolbar-stat" in css_response.text


def test_pages_do_not_render_utc_iso_time_strings(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "+00:00" not in response.text
    assert "UTC" not in response.text
