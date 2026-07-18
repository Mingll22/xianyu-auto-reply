function getByPath(source, path) {
  return String(path || "").split(".").reduce((value, key) => {
    if (value == null || key === "") {
      return undefined;
    }
    return value[key];
  }, source);
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function parseJsonScript(id, fallback = {}) {
  const element = document.getElementById(id);
  if (!element) {
    return fallback;
  }
  try {
    return JSON.parse(element.textContent || "{}");
  } catch (error) {
    return fallback;
  }
}

function formatFieldValue(element, value) {
  const empty = element.dataset.empty || "-";
  if (value == null || value === "") {
    return empty;
  }
  if (element.dataset.format === "seconds") {
    return `${value} 秒`;
  }
  return String(value);
}

function applyBadgeState(element, state) {
  if (!element) {
    return;
  }
  element.dataset.state = state || "queued";
}

function resolveBooleanBinding(element, payload) {
  const raw = Boolean(getByPath(payload, element.dataset.booleanField));
  element.textContent = raw ? element.dataset.trueLabel || "" : element.dataset.falseLabel || "";
  applyBadgeState(element, raw ? element.dataset.trueState : element.dataset.falseState);
}

function resolveTextBinding(element, payload) {
  const value = getByPath(payload, element.dataset.statusField);
  element.textContent = formatFieldValue(element, value);
  if (element.dataset.kind === "badge") {
    applyBadgeState(element, value || "queued");
  }
}

function updateProgressBars(payload) {
  document.querySelectorAll("[data-progress-current-field], [data-progress-current]").forEach((track) => {
    const currentValue = track.dataset.progressCurrentField
      ? Number(getByPath(payload, track.dataset.progressCurrentField) || 0)
      : Number(track.dataset.progressCurrent || 0);
    const totalValue = track.dataset.progressTotalField
      ? Number(getByPath(payload, track.dataset.progressTotalField) || 0)
      : Number(track.dataset.progressTotal || 0);
    const fill = track.querySelector(".progress-bar");
    const ratio = totalValue > 0 ? Math.max(0, Math.min(100, (currentValue / totalValue) * 100)) : 0;
    if (fill) {
      fill.style.width = `${ratio}%`;
    }
  });
}

function renderStatus(payload) {
  document.querySelectorAll("[data-status-field]").forEach((element) => resolveTextBinding(element, payload));
  document.querySelectorAll("[data-boolean-field]").forEach((element) => resolveBooleanBinding(element, payload));
  updateProgressBars(payload);
}

function normalizeToastTone(tone) {
  if (tone === "danger") {
    return "error";
  }
  return tone || "info";
}

function showToast(message, type = "info", options = {}) {
  const stack = document.querySelector("[data-ui-feedback]");
  const normalizedType = normalizeToastTone(type);
  if (!stack || !message) {
    return;
  }
  const item = document.createElement("div");
  item.className = `toast toast-${normalizedType}`;
  item.setAttribute("role", normalizedType === "error" ? "alert" : "status");
  item.innerHTML = `
    <div class="toast-copy">${escapeHtml(message)}</div>
    <button class="toast-close" type="button" aria-label="关闭提醒">×</button>
  `;
  stack.prepend(item);
  item.querySelector(".toast-close")?.addEventListener("click", () => item.remove());
  const duration = Number(options.duration || (normalizedType === "error" ? 6500 : 4500));
  if (duration > 0) {
    window.setTimeout(() => item.remove(), duration);
  }
}

function pushFeedback(message, tone = "warning") {
  showToast(message, tone);
}

function setButtonGroupBusy(selector, busy, pendingText) {
  document.querySelectorAll(selector).forEach((button) => {
    if (!button.dataset.originalText) {
      button.dataset.originalText = button.textContent.trim();
    }
    button.disabled = busy;
    button.textContent = busy ? pendingText : button.dataset.originalText;
  });
}

async function fetchStatusAndRender() {
  const response = await apiFetch("/api/status", { toast: false });
  if (!response.ok) {
    return null;
  }
  const payload = await response.json();
  renderStatus(payload);
  return payload;
}

async function extractErrorMessage(response) {
  let detail = "";
  try {
    const contentType = response.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      const payload = await response.json();
      detail = payload?.message || payload?.detail || payload?.error_message || payload?.error || "";
    } else {
      detail = (await response.text()).trim();
    }
  } catch (error) {
    detail = "";
  }
  const normalized = detail.replace(/\s+/g, " ").trim();
  return normalized || "服务返回异常响应";
}

async function apiFetch(url, options = {}) {
  const { toast = true, ...fetchOptions } = options;
  try {
    const response = await fetch(url, fetchOptions);
    if (!response.ok) {
      const detail = await extractErrorMessage(response);
      const error = new Error(detail);
      error.status = response.status;
      error.__toastShown = true;
      if (toast) {
        showToast(`请求失败：${response.status} ${detail}`, "error");
      }
      throw error;
    }
    return response;
  } catch (error) {
    if (toast && !error.__toastShown) {
      showToast("网络异常或服务不可用", "error");
      error.__toastShown = true;
    }
    throw error;
  }
}

async function apiFetchJson(url, options = {}) {
  const response = await apiFetch(url, options);
  return response.json();
}

async function apiFetchText(url, options = {}) {
  const response = await apiFetch(url, options);
  return response.text();
}

const drawer = {
  shell: null,
  backdrop: null,
  body: null,
  title: null,
  currentUrl: "",
  currentTitle: "",
};

async function openDrawer(url, title = "详情") {
  if (!drawer.shell || !url) {
    return;
  }
  drawer.currentUrl = url;
  drawer.currentTitle = title;
  drawer.title.textContent = title;
  drawer.body.innerHTML = '<div class="drawer-loading">正在加载…</div>';
  drawer.shell.hidden = false;
  drawer.backdrop.hidden = false;
  drawer.shell.setAttribute("aria-hidden", "false");
  document.body.classList.add("drawer-open");
  try {
    drawer.body.innerHTML = await apiFetchText(url, {
      toast: true,
      headers: {
        "X-Requested-With": "fetch",
      },
    });
  } catch (error) {
    drawer.body.innerHTML = `<div class="empty-inline">加载失败：${escapeHtml(error.message || "unknown error")}</div>`;
  }
}

function closeDrawer() {
  if (!drawer.shell) {
    return;
  }
  drawer.shell.hidden = true;
  drawer.backdrop.hidden = true;
  drawer.shell.setAttribute("aria-hidden", "true");
  drawer.body.innerHTML = "";
  drawer.currentUrl = "";
  document.body.classList.remove("drawer-open");
}

function initDrawer() {
  drawer.shell = document.querySelector("[data-drawer]");
  drawer.backdrop = document.querySelector("[data-drawer-backdrop]");
  drawer.body = document.querySelector("[data-drawer-content]");
  drawer.title = document.querySelector("[data-drawer-title]");
  if (!drawer.shell) {
    return;
  }
  document.addEventListener("click", (event) => {
    const trigger = event.target.closest("[data-drawer-url]");
    if (trigger) {
      event.preventDefault();
      openDrawer(trigger.dataset.drawerUrl, trigger.dataset.drawerTitle || "详情");
      return;
    }
    if (event.target.closest("[data-drawer-close]") || event.target === drawer.backdrop) {
      closeDrawer();
    }
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !drawer.shell.hidden) {
      closeDrawer();
    }
  });
  const initialUrl = document.body.dataset.initialDrawerUrl || "";
  if (initialUrl) {
    openDrawer(initialUrl, document.body.dataset.initialDrawerTitle || "详情");
  }
}

async function triggerCollect() {
  setButtonGroupBusy("[data-collect-button]", true, "正在启动...");
  try {
    const payload = await apiFetchJson("/api/collect", { method: "POST" });
    pushFeedback(`已启动采集 #${payload.run_id || ""}`.trim(), "success");
    await fetchStatusAndRender();
  } catch (error) {
    pushFeedback("采集启动失败", "danger");
  } finally {
    window.setTimeout(() => setButtonGroupBusy("[data-collect-button]", false, ""), 4000);
  }
}

async function testAuth() {
  setButtonGroupBusy("[data-test-auth-button]", true, "测试中...");
  try {
    const payload = await apiFetchJson("/api/auth/test", { method: "POST" });
    if (payload.success) {
      pushFeedback(payload.message || "登录验证成功", "success");
    } else {
      pushFeedback(payload.error_message || "登录验证失败", "danger");
    }
    document.querySelectorAll("[data-auth-feedback]").forEach((element) => {
      element.hidden = false;
      element.classList.toggle("warning", !payload.success);
      element.classList.toggle("success", Boolean(payload.success));
      element.textContent = payload.message || payload.error_message || "";
    });
    await fetchStatusAndRender();
    if (drawer.currentUrl === "/partials/settings") {
      await openDrawer("/partials/settings", "配置");
    }
  } catch (error) {
    pushFeedback("登录验证失败", "danger");
  } finally {
    setButtonGroupBusy("[data-test-auth-button]", false, "");
  }
}

async function handleSettingsSubmit(form) {
  const submitButton = form.querySelector('button[type="submit"]');
  if (submitButton) {
    submitButton.disabled = true;
  }
  try {
    const payload = await apiFetchJson("/api/settings", {
      method: "POST",
      body: new FormData(form),
    });
    pushFeedback(payload.message || "已保存", payload.success ? "success" : "warning");
    await fetchStatusAndRender();
    await openDrawer("/partials/settings", "配置");
  } catch (error) {
    pushFeedback("保存失败", "danger");
  } finally {
    if (submitButton) {
      submitButton.disabled = false;
    }
  }
}

function buildQuery(params) {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value == null || value === "" || value === false) {
      return;
    }
    search.set(key, String(value));
  });
  return search.toString();
}

function clampLimit(value) {
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) {
    return 50;
  }
  return Math.max(10, Math.min(200, parsed));
}

function formatCnDateTime(value) {
  if (value === null || value === undefined || value === "") {
    return "-";
  }
  const text = String(value).trim();
  if (!text) {
    return "-";
  }
  const normalized = text.endsWith("Z") ? `${text.slice(0, -1)}+00:00` : text;
  const date = new Date(normalized);
  if (Number.isNaN(date.getTime())) {
    return text;
  }
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(date).replace(/\//g, "-");
}

function formatPercent(value) {
  if (value === null || value === undefined || value === "") {
    return "-";
  }
  const parsed = Number(value);
  if (Number.isNaN(parsed)) {
    return "-";
  }
  return `${parsed.toFixed(2)}%`;
}

function displayCategoryPath(path) {
  const raw = String(path || "").trim();
  if (!raw) {
    return "-";
  }
  if (raw === "全部分类") {
    return "全部商品";
  }
  if (raw.startsWith("全部分类 / ")) {
    const trimmed = raw.slice("全部分类 / ".length).trim();
    return trimmed || "全部商品";
  }
  return raw;
}

function compactCategoryPath(path, maxParts = 2) {
  const display = displayCategoryPath(path);
  if (display === "-" || display === "全部商品") {
    return display;
  }
  const parts = display.split("/").map((part) => part.trim()).filter(Boolean);
  if (parts.length <= maxParts) {
    return parts.join(" / ");
  }
  return parts.slice(-maxParts).join(" / ");
}

function renderProductSubtitle(item) {
  const parts = [
    item.standard,
    item.type,
    item.brandname,
  ].map((value) => String(value || "").trim()).filter((value) => value && value !== "-");
  return [...new Set(parts)].join(" · ");
}

function createProductsController() {
  const root = document.querySelector("[data-products-root]");
  if (!root) {
    return null;
  }

  const state = {
    query: {
      q: "",
      only_in_stock: false,
      only_updated: false,
      limit: 50,
      offset: 0,
      category_typeid: "00000",
      include_children: true,
      ...parseJsonScript("products-page-config", {}),
    },
    categories: [],
    selectedCategory: null,
    expandedIds: new Set(),
    treeSearch: "",
  };

  const treeRegion = document.getElementById("category-tree-region");
  const tableRegion = document.getElementById("products-table-region");
  const paginationRegion = document.getElementById("products-pagination");
  const summary = document.querySelector("[data-products-summary]");
  const categorySummaries = Array.from(root.querySelectorAll("[data-category-summary]"));
  const filterForm = root.querySelector("[data-products-filters]");
  const defaultCategoryRe = root.dataset.defaultCategoryRe || "";
  const openPanelButton = root.querySelector("[data-open-category-panel]");
  const closePanelButton = root.querySelector("[data-close-category-panel]");
  const categoryPanel = root.querySelector("[data-category-panel]");
  const categoryBackdrop = root.querySelector("[data-category-backdrop]");
  const categorySearchInput = root.querySelector("[data-category-search]");
  const categoryScope = root.querySelector("[data-category-scope]");
  const exportDropdown = root.querySelector("[data-export-dropdown]");
  const exportTrigger = root.querySelector("[data-export-trigger]");
  const exportMenu = root.querySelector("[data-export-menu]");

  function flattenCategories(nodes, bucket = []) {
    nodes.forEach((item) => {
      bucket.push(item);
      flattenCategories(item.children || [], bucket);
    });
    return bucket;
  }

  function findInitialCategory(items) {
    const flat = flattenCategories(items, []);
    if (state.query.category_typeid) {
      return flat.find((item) => item.typeid === state.query.category_typeid) || null;
    }
    return flat.find((item) => item.typeid === "00000") || flat[0] || null;
  }

  function findNodeByTypeid(nodes, typeid) {
    for (const node of nodes) {
      if (node.typeid === typeid) {
        return node;
      }
      const childMatch = findNodeByTypeid(node.children || [], typeid);
      if (childMatch) {
        return childMatch;
      }
    }
    return null;
  }

  function collectAncestorIds(nodes, targetTypeid, trail = []) {
    for (const node of nodes) {
      const nextTrail = [...trail, String(node.id || node.typeid || "")];
      if (node.typeid === targetTypeid) {
        return nextTrail;
      }
      const childTrail = collectAncestorIds(node.children || [], targetTypeid, nextTrail);
      if (childTrail.length) {
        return childTrail;
      }
    }
    return [];
  }

  function rememberExpandedPath(typeid) {
    collectAncestorIds(state.categories, typeid).forEach((nodeId) => {
      if (nodeId) {
        state.expandedIds.add(nodeId);
      }
    });
  }

  function updateCategorySummary() {
    const selected = state.selectedCategory;
    const fullPath = displayCategoryPath(selected?.path || selected?.text || "");
    const selectedPath = compactCategoryPath(fullPath, 2);
    const text = selected
      ? `${selectedPath} · ${selected.subtree_product_count || 0}`
      : "未选择";
    categorySummaries.forEach((element) => {
      element.textContent = text;
      element.title = selected
        ? `${fullPath} · 商品 ${selected.subtree_product_count || 0}（直接归属 ${selected.direct_product_count || 0}）`
        : text;
    });
  }

  function updateToolbarSummary(total = 0, offset = state.query.offset, limit = state.query.limit) {
    if (!summary) {
      return;
    }
    const selected = state.selectedCategory;
    const fullPath = displayCategoryPath(selected?.path || selected?.text || "");
    const compactPath = compactCategoryPath(fullPath, 2);
    const start = offset + 1 > total ? 0 : offset + 1;
    const end = total > 0 ? Math.min(offset + limit, total) : 0;
    summary.textContent = `${compactPath} · 商品 ${total} · 当前 ${start}-${end}`;
    summary.title = `${fullPath} · 商品 ${total} · 当前 ${start}-${end}`;
  }

  function openCategoryPanel() {
    if (!categoryPanel || !categoryBackdrop) {
      return;
    }
    categoryPanel.hidden = false;
    categoryBackdrop.hidden = false;
    categoryPanel.setAttribute("aria-hidden", "false");
    document.body.classList.add("category-panel-open");
    if (categorySearchInput) {
      window.setTimeout(() => categorySearchInput.focus(), 30);
    }
  }

  function closeCategoryPanel() {
    if (!categoryPanel || !categoryBackdrop) {
      return;
    }
    categoryPanel.hidden = true;
    categoryBackdrop.hidden = true;
    categoryPanel.setAttribute("aria-hidden", "true");
    document.body.classList.remove("category-panel-open");
  }

  function syncExportLinks() {
    if (!exportMenu) {
      return;
    }
    const params = {
      q: state.query.q,
      only_in_stock: state.query.only_in_stock ? "true" : "",
      only_updated: state.query.only_updated ? "true" : "",
      category_typeid: state.query.category_typeid,
      include_children: "true",
    };
    exportMenu.innerHTML = `
      <a class="toolbar-menu-item" href="/api/export/products.csv?${buildQuery(params)}" data-export-format="csv" data-export-download download role="menuitem">导出 CSV</a>
      <a class="toolbar-menu-item" href="/api/export/products.xlsx?${buildQuery(params)}" data-export-format="xlsx" data-export-download download role="menuitem">导出 Excel</a>
    `;
  }

  function buildPageItems(currentPage, totalPages) {
    if (totalPages <= 7) {
      return Array.from({ length: totalPages }, (_, index) => index + 1);
    }
    const pages = new Set([1, totalPages]);
    for (let page = currentPage - 1; page <= currentPage + 1; page += 1) {
      if (page > 1 && page < totalPages) {
        pages.add(page);
      }
    }
    if (currentPage <= 3) {
      pages.add(2);
      pages.add(3);
      pages.add(4);
    }
    if (currentPage >= totalPages - 2) {
      pages.add(totalPages - 1);
      pages.add(totalPages - 2);
      pages.add(totalPages - 3);
    }
    const ordered = Array.from(pages).filter((page) => page >= 1 && page <= totalPages).sort((left, right) => left - right);
    const result = [];
    ordered.forEach((page, index) => {
      if (index > 0 && page - ordered[index - 1] > 1) {
        result.push("ellipsis");
      }
      result.push(page);
    });
    return result;
  }

  function renderPagination(payload) {
    const currentPage = Number(payload.current_page || 1);
    const totalPages = Number(payload.total_pages || 1);
    const items = buildPageItems(currentPage, totalPages);
    return `
      <div class="pager-summary">共 ${payload.total} 条 · 第 ${currentPage} / ${totalPages} 页</div>
      <div class="pager-controls">
        <button class="ghost-button pagination-btn" type="button" data-product-page="${Math.max(1, currentPage - 1)}" ${payload.has_prev ? "" : "disabled"}>上一页</button>
        ${items.map((item) => {
          if (item === "ellipsis") {
            return '<span class="pager-ellipsis" aria-hidden="true">…</span>';
          }
          const active = item === currentPage;
          return `<button class="ghost-button pagination-btn ${active ? "is-current" : ""}" type="button" data-product-page="${item}" ${active ? 'aria-current="page" disabled' : ""}>${item}</button>`;
        }).join("")}
        <button class="ghost-button pagination-btn" type="button" data-product-page="${Math.min(totalPages, currentPage + 1)}" ${payload.has_next ? "" : "disabled"}>下一页</button>
      </div>
    `;
  }

  function setExportMenuOpen(open) {
    if (!exportMenu || !exportTrigger) {
      return;
    }
    exportMenu.hidden = !open;
    exportTrigger.setAttribute("aria-expanded", open ? "true" : "false");
  }

  function renderTreeNodes(nodes, depth = 0) {
    const normalizedSearch = state.treeSearch.trim().toLowerCase();
    const parts = nodes.map((node) => renderTreeNode(node, depth, normalizedSearch)).filter(Boolean);
    if (!parts.length) {
      return '<div class="empty-inline">未找到匹配分类</div>';
    }
    return `
      <ul class="tree-level">
        ${parts.join("")}
      </ul>
    `;
  }

  function renderTreeNode(node, depth, normalizedSearch) {
    const children = node.children || [];
    const childHtml = children.map((child) => renderTreeNode(child, depth + 1, normalizedSearch)).filter(Boolean);
    const selfMatches = !normalizedSearch || String(node.text || "").toLowerCase().includes(normalizedSearch);
    if (normalizedSearch && !selfMatches && !childHtml.length) {
      return "";
    }
    const nodeId = String(node.id || node.typeid || "");
    const hasChildren = Boolean(children.length);
    const isExpanded = normalizedSearch ? (selfMatches || childHtml.length > 0) : state.expandedIds.has(nodeId);
    const total = Number(node.subtree_product_count || 0);
    const active = state.selectedCategory && state.selectedCategory.typeid === node.typeid;
    const pathLine = normalizedSearch && node.path
      ? `<span class="tree-path">${escapeHtml(displayCategoryPath(node.path))}</span>`
      : "";
    return `
      <li class="tree-node">
        <div class="tree-node-row ${active ? "is-active" : ""} ${depth === 0 ? "is-root" : ""}" style="--depth:${depth}">
          <button
            class="tree-toggle ${hasChildren ? "" : "is-empty"}"
            type="button"
            data-tree-toggle="${escapeHtml(nodeId)}"
            aria-label="${isExpanded ? "折叠" : "展开"}"
            ${hasChildren ? "" : "disabled"}
          >${hasChildren ? (isExpanded ? "▾" : "▸") : ""}</button>
          <button class="tree-button" type="button" data-category-node data-category-typeid="${escapeHtml(node.typeid || "")}" data-category-id="${escapeHtml(node.id || "")}">
            <span class="tree-text-group">
              <span class="tree-text">${escapeHtml(node.text || "-")}</span>
              ${pathLine}
            </span>
            <span class="tree-count" title="子树商品 ${total}，直接归属 ${Number(node.direct_product_count || 0)}">
              <strong>${total}</strong>
            </span>
          </button>
          <button class="tree-meta-button" type="button" data-drawer-url="/partials/categories/${escapeHtml(node.id || "")}" data-drawer-title="分类详情">
            ···
          </button>
        </div>
        ${hasChildren && isExpanded ? `<div class="tree-children">${renderTreeNodes(children, depth + 1)}</div>` : ""}
      </li>
    `;
  }

  function renderProducts(payload) {
    const priceField = payload.price_display?.field || "preprice";
    const fieldLabels = payload.field_labels || {};
    const priceLabel = payload.price_display?.label || fieldLabels.preprice || "批发价格";
    const secondaryPriceLabel = fieldLabels.preprice2 || "最低卖价";
    updateToolbarSummary(payload.total, payload.offset, payload.limit);
    if (!payload.items.length) {
      tableRegion.innerHTML = '<div class="empty-state"><h3>暂无数据</h3><p>当前分类或搜索条件下没有商品。</p></div>';
    } else {
      tableRegion.innerHTML = `
        <div class="product-table-wrap">
        <table class="data-table product-table">
          <colgroup>
            <col class="col-code">
            <col class="col-name">
            <col class="col-category">
            <col class="col-unit">
            <col class="col-qty">
            <col class="col-price">
            <col class="col-min-price">
            <col class="col-cost">
            <col class="col-margin">
            <col class="col-time">
            <col class="col-action">
          </colgroup>
          <thead>
            <tr class="product-row product-row-head">
              <th class="cell cell-code">商品编号</th>
              <th class="cell cell-name">商品名称</th>
              <th class="cell cell-category">分类</th>
              <th class="cell cell-unit">单位</th>
              <th class="cell cell-qty">数量</th>
              <th class="cell cell-price">${escapeHtml(priceLabel)}</th>
              <th class="cell cell-min-price">${escapeHtml(secondaryPriceLabel)}</th>
              <th class="cell cell-cost">成本</th>
              <th class="cell cell-margin">毛利率</th>
              <th class="cell cell-time">更新时间</th>
              <th class="cell cell-action">详情</th>
            </tr>
          </thead>
          <tbody>
            ${payload.items.map((item) => {
              const categoryPaths = Array.isArray(item.matched_category_path_display) && item.matched_category_path_display.length
                ? item.matched_category_path_display
                : (Array.isArray(item.matched_category_path) ? item.matched_category_path.map((path) => displayCategoryPath(path)) : []);
              const compactCategoryPaths = Array.isArray(item.matched_category_path_compact) && item.matched_category_path_compact.length
                ? item.matched_category_path_compact
                : categoryPaths.map((path) => compactCategoryPath(path, 2));
              const categoryDisplay = compactCategoryPaths[0]
                ? `${compactCategoryPaths[0]}${compactCategoryPaths.length > 1 ? ` +${compactCategoryPaths.length - 1}` : ""}`
                : "-";
              const subtitle = renderProductSubtitle(item);
              const dataState = item.data_state === "updated" || item.is_recently_updated ? "updated" : "old";
              return `
              <tr class="product-row is-${escapeHtml(dataState)}">
                <td class="cell cell-code mono cell-text">${escapeHtml(item.usercode || "-")}</td>
                <td class="cell cell-name cell-text">
                  <span class="cell-main">${escapeHtml(item.fullname || item.name || "-")}</span>
                  ${subtitle ? `<span class="cell-sub">${escapeHtml(subtitle)}</span>` : ""}
                </td>
                <td class="cell cell-category truncate-cell cell-text" title="${escapeHtml(categoryPaths.join('；') || '-')}">${escapeHtml(categoryDisplay)}</td>
                <td class="cell cell-unit cell-text">${escapeHtml(item.unit1 || item.ptypeunit || "-")}</td>
                <td class="cell cell-qty">${escapeHtml(item.qty ?? 0)}</td>
                <td class="cell cell-price">${escapeHtml(item[priceField] ?? "-")}</td>
                <td class="cell cell-min-price">${escapeHtml(item.preprice2 ?? "-")}</td>
                <td class="cell cell-cost">${escapeHtml(item.costprice ?? "-")}</td>
                <td class="cell cell-margin">${escapeHtml(formatPercent(item.grossprofit))}</td>
                <td class="cell cell-time cell-text ${dataState === "updated" ? "is-updated" : ""}">${escapeHtml(item.updated_at_display || formatCnDateTime(item.updated_at))}</td>
                <td class="cell cell-action"><button class="table-link" type="button" data-product-detail data-drawer-url="/partials/products/${escapeHtml(item.product_key || item.id)}" data-drawer-title="商品详情">详情</button></td>
              </tr>
            `;
            }).join("")}
          </tbody>
        </table>
        </div>
      `;
    }

    paginationRegion.innerHTML = renderPagination(payload);
    history.replaceState(null, "", `/products?${buildQuery(state.query)}`);
    syncExportLinks();
  }

  async function loadCategories() {
    try {
      const payload = await apiFetchJson("/api/categories/tree?scope=configured");
      state.categories = payload.items || [];
      if (categoryScope) {
        categoryScope.textContent = payload.scope === "all"
          ? "范围：全部分类"
          : `范围：${payload.configured_category_re || "全部分类"}`;
      }
      state.selectedCategory = findInitialCategory(state.categories);
      if (state.selectedCategory) {
        state.query.category_typeid = state.selectedCategory.typeid || "00000";
        rememberExpandedPath(state.selectedCategory.typeid);
      }
      updateCategorySummary();
      treeRegion.innerHTML = renderTreeNodes(state.categories);
    } catch (error) {
      treeRegion.innerHTML = '<div class="empty-inline">分类树加载失败</div>';
    }
  }

  async function loadProducts() {
    updateToolbarSummary(0, state.query.offset, state.query.limit);
    tableRegion.innerHTML = '<div class="loading-block">正在加载商品…</div>';
    try {
      const payload = await apiFetchJson(`/api/products?${buildQuery(state.query)}`);
      renderProducts(payload);
    } catch (error) {
      if (summary) {
        summary.textContent = "加载失败";
        summary.title = "加载失败";
      }
      tableRegion.innerHTML = '<div class="empty-inline">商品加载失败，请稍后重试。</div>';
    }
  }

  function applyFormToState() {
    const formData = new FormData(filterForm);
    state.query.q = String(formData.get("q") || "");
    state.query.only_in_stock = formData.get("only_in_stock") === "on";
    state.query.only_updated = formData.get("only_updated") === "on";
    state.query.limit = clampLimit(formData.get("limit"));
    state.query.offset = 0;
  }

  function syncForm() {
    filterForm.elements.q.value = state.query.q || "";
    filterForm.elements.only_in_stock.checked = Boolean(state.query.only_in_stock);
    filterForm.elements.only_updated.checked = Boolean(state.query.only_updated);
    filterForm.elements.limit.value = String(clampLimit(state.query.limit));
    updateToolbarSummary(0, state.query.offset, state.query.limit);
  }

  root.addEventListener("submit", async (event) => {
    if (event.target !== filterForm) {
      return;
    }
    event.preventDefault();
    applyFormToState();
    await loadProducts();
  });

  filterForm?.addEventListener("change", async (event) => {
    const target = event.target;
    if (!(target instanceof HTMLInputElement || target instanceof HTMLSelectElement)) {
      return;
    }
    if (!target.matches("[data-only-in-stock], [data-only-updated], [data-limit-select]")) {
      return;
    }
    applyFormToState();
    await loadProducts();
  });

  root.addEventListener("click", async (event) => {
    const detailTrigger = event.target.closest("[data-product-detail]");
    if (detailTrigger) {
      return;
    }
    const exportButton = event.target.closest("[data-export-trigger]");
    if (exportButton) {
      event.preventDefault();
      setExportMenuOpen(exportMenu?.hidden);
      return;
    }
    if (event.target.closest("[data-export-format]")) {
      setExportMenuOpen(false);
      return;
    }
    const categoryButton = event.target.closest("[data-category-node]");
    if (categoryButton) {
      state.query.offset = 0;
      state.query.category_typeid = categoryButton.dataset.categoryTypeid || "";
      state.selectedCategory = findNodeByTypeid(state.categories, state.query.category_typeid);
      if (state.selectedCategory) {
        rememberExpandedPath(state.selectedCategory.typeid);
      }
      updateCategorySummary();
      treeRegion.innerHTML = renderTreeNodes(state.categories);
      await loadProducts();
      return;
    }
    const toggleButton = event.target.closest("[data-tree-toggle]");
    if (toggleButton) {
      const nodeId = toggleButton.dataset.treeToggle || "";
      if (nodeId) {
        if (state.expandedIds.has(nodeId)) {
          state.expandedIds.delete(nodeId);
        } else {
          state.expandedIds.add(nodeId);
        }
        treeRegion.innerHTML = renderTreeNodes(state.categories);
      }
      return;
    }
    const paginationPageButton = event.target.closest("[data-product-page]");
    if (paginationPageButton) {
      const targetPage = Number(paginationPageButton.dataset.productPage || 1);
      if (paginationPageButton.disabled || paginationPageButton.classList.contains("is-current")) {
        return;
      }
      if (targetPage) {
        state.query.offset = Math.max(0, (targetPage - 1) * clampLimit(state.query.limit));
      }
      await loadProducts();
    }
  });

  openPanelButton?.addEventListener("click", openCategoryPanel);
  closePanelButton?.addEventListener("click", closeCategoryPanel);
  categoryBackdrop?.addEventListener("click", closeCategoryPanel);
  categorySearchInput?.addEventListener("input", () => {
    state.treeSearch = categorySearchInput.value || "";
    treeRegion.innerHTML = renderTreeNodes(state.categories);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && categoryPanel && !categoryPanel.hidden) {
      closeCategoryPanel();
    }
    if (event.key === "Escape") {
      setExportMenuOpen(false);
    }
  });
  document.addEventListener("click", (event) => {
    if (!exportDropdown || exportDropdown.contains(event.target)) {
      return;
    }
    setExportMenuOpen(false);
  });

  return {
    async init() {
      syncForm();
      await loadCategories();
      await loadProducts();
    },
  };
}

function createRunsController() {
  const root = document.querySelector("[data-runs-page]");
  if (!root) {
    return null;
  }
  const state = {
    ...parseJsonScript("runs-page-config", {}),
  };
  const tableRegion = document.getElementById("runs-table-region");
  const paginationRegion = document.getElementById("runs-pagination");
  const summary = document.querySelector("[data-runs-summary]");

  function renderRuns(payload) {
    summary.textContent = `共 ${payload.total} 条，当前 ${payload.offset + 1 > payload.total ? 0 : payload.offset + 1} - ${Math.min(payload.offset + payload.limit, payload.total)}`;
    if (!payload.items.length) {
      tableRegion.innerHTML = '<div class="empty-state"><h3>暂无采集记录</h3><p>还没有运行记录。</p></div>';
    } else {
      tableRegion.innerHTML = `
        <table class="data-table">
          <thead>
            <tr>
              <th>ID</th>
              <th>状态</th>
              <th>阶段</th>
              <th>开始时间</th>
              <th>节点</th>
              <th>分页</th>
              <th>商品数</th>
              <th>当前节点</th>
              <th>错误</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            ${payload.items.map((run) => `
              <tr class="${run.status === "failed" ? "row-error" : ""}">
                <td class="mono">#${escapeHtml(run.id)}</td>
                <td><span class="status-badge" data-state="${escapeHtml(run.status || "queued")}">${escapeHtml(run.status || "-")}</span></td>
                <td>${escapeHtml(run.stage || "-")}</td>
                <td>${escapeHtml(run.started_at_display || formatCnDateTime(run.started_at))}</td>
                <td>${escapeHtml(run.completed_node_count || 0)}/${escapeHtml(run.matched_node_count || 0)}</td>
                <td>${escapeHtml(run.success_page_count || 0)}/${escapeHtml(run.failed_page_count || 0)}/${escapeHtml(run.requested_page_count || 0)}</td>
                <td>${escapeHtml(run.total_product_count || 0)}</td>
                <td class="truncate-cell">${escapeHtml(run.current_node_text || "-")}</td>
                <td class="truncate-cell">${escapeHtml(run.error_message || "-")}</td>
                <td><button class="table-link" type="button" data-drawer-url="/partials/runs/${escapeHtml(run.id)}" data-drawer-title="采集详情 #${escapeHtml(run.id)}">详情</button></td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      `;
    }
    paginationRegion.innerHTML = `
      <div class="pager-summary">offset ${payload.offset} / ${payload.total}</div>
      <div class="pager-controls">
        <button class="ghost-button" type="button" data-runs-offset="${Math.max(0, payload.offset - payload.limit)}" ${payload.has_prev ? "" : "disabled"}>上一页</button>
        <button class="ghost-button" type="button" data-runs-offset="${payload.offset + payload.limit}" ${payload.has_next ? "" : "disabled"}>下一页</button>
      </div>
    `;
  }

  async function loadRuns() {
    tableRegion.innerHTML = '<div class="loading-block">正在加载采集记录…</div>';
    try {
      const payload = await apiFetchJson(`/api/runs?${buildQuery(state)}`);
      renderRuns(payload);
    } catch (error) {
      summary.textContent = "加载失败";
      tableRegion.innerHTML = '<div class="empty-inline">采集记录加载失败，请稍后重试。</div>';
    }
  }

  root.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-runs-offset]");
    if (!button) {
      return;
    }
    state.offset = Number(button.dataset.runsOffset || 0);
    await loadRuns();
  });

  return {
    async init() {
      state.limit = clampLimit(state.limit);
      state.offset = Math.max(0, Number(state.offset || 0));
      await loadRuns();
    },
    refresh: loadRuns,
  };
}

function createLogsController() {
  const root = document.querySelector("[data-logs-page]");
  if (!root) {
    return null;
  }
  const state = {
    only_failed: false,
    ...parseJsonScript("logs-page-config", {}),
  };
  const tableRegion = document.getElementById("logs-table-region");
  const paginationRegion = document.getElementById("logs-pagination");
  const summary = document.querySelector("[data-logs-summary]");

  function renderLogs(payload) {
    summary.textContent = `共 ${payload.total} 条，当前 ${payload.offset + 1 > payload.total ? 0 : payload.offset + 1} - ${Math.min(payload.offset + payload.limit, payload.total)}`;
    if (!payload.items.length) {
      tableRegion.innerHTML = '<div class="empty-state"><h3>暂无日志</h3><p>当前条件下没有日志。</p></div>';
    } else {
      tableRegion.innerHTML = `
        <table class="data-table">
          <thead>
            <tr>
              <th>时间</th>
              <th>阶段</th>
              <th>状态</th>
              <th>耗时</th>
              <th>摘要</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            ${payload.items.map((log) => `
              <tr class="${log.success ? "" : "row-error"}">
                <td>${escapeHtml(log.created_at_display || formatCnDateTime(log.created_at))}</td>
                <td>${escapeHtml(log.phase || "-")}</td>
                <td><span class="status-badge" data-state="${log.success ? "success" : "failed"}">${escapeHtml(log.status_code || (log.success ? "OK" : "-"))}</span></td>
                <td>${escapeHtml(log.duration_ms || "-")}</td>
                <td class="truncate-cell">${escapeHtml(log.error_summary || (log.success ? "请求成功" : "-"))}</td>
                <td><button class="table-link" type="button" data-drawer-url="/partials/logs/${escapeHtml(log.id)}" data-drawer-title="日志详情">详情</button></td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      `;
    }
    paginationRegion.innerHTML = `
      <div class="pager-summary">offset ${payload.offset} / ${payload.total}</div>
      <div class="pager-controls">
        <button class="ghost-button" type="button" data-logs-offset="${Math.max(0, payload.offset - payload.limit)}" ${payload.has_prev ? "" : "disabled"}>上一页</button>
        <button class="ghost-button" type="button" data-logs-offset="${payload.offset + payload.limit}" ${payload.has_next ? "" : "disabled"}>下一页</button>
      </div>
    `;
  }

  async function loadLogs() {
    tableRegion.innerHTML = '<div class="loading-block">正在加载日志…</div>';
    const params = { ...state, only_failed: state.only_failed ? "true" : "" };
    try {
      const payload = await apiFetchJson(`/api/logs?${buildQuery(params)}`);
      renderLogs(payload);
    } catch (error) {
      summary.textContent = "加载失败";
      tableRegion.innerHTML = '<div class="empty-inline">日志加载失败，请稍后重试。</div>';
    }
  }

  root.addEventListener("click", async (event) => {
    const offsetButton = event.target.closest("[data-logs-offset]");
    if (offsetButton) {
      state.offset = Number(offsetButton.dataset.logsOffset || 0);
      await loadLogs();
      return;
    }
    const filterButton = event.target.closest("[data-logs-filter]");
    if (filterButton) {
      state.only_failed = filterButton.dataset.logsFilter === "failed";
      state.offset = 0;
      await loadLogs();
    }
  });

  return {
    async init() {
      state.limit = clampLimit(state.limit);
      state.offset = Math.max(0, Number(state.offset || 0));
      state.only_failed = Boolean(state.only_failed);
      await loadLogs();
    },
    refresh: loadLogs,
  };
}

function bindActions() {
  document.addEventListener("click", (event) => {
    if (event.target.closest("[data-collect-button]")) {
      triggerCollect();
      return;
    }
    if (event.target.closest("[data-test-auth-button]")) {
      testAuth();
    }
  });

  document.addEventListener("submit", (event) => {
    const settingsForm = event.target.closest("[data-settings-form]");
    if (settingsForm) {
      event.preventDefault();
      handleSettingsSubmit(settingsForm);
    }
  });
}

function startStatusPolling(controllers) {
  if (document.body.dataset.autoRefresh === "off") {
    return;
  }
  window.setInterval(async () => {
    try {
      const payload = await fetchStatusAndRender();
      if (!payload) {
        return;
      }
      if (controllers.runs && (document.body.dataset.page === "runs" || payload.collect_running)) {
        controllers.runs.refresh();
      }
    } catch (error) {
      return;
    }
  }, 5000);
}

document.addEventListener("DOMContentLoaded", async () => {
  bindActions();
  initDrawer();
  updateProgressBars({});

  const controllers = {
    products: createProductsController(),
    runs: createRunsController(),
    logs: createLogsController(),
  };

  try {
    await fetchStatusAndRender();
    if (controllers.products) {
      await controllers.products.init();
    }
    if (controllers.runs) {
      await controllers.runs.init();
    }
    if (controllers.logs) {
      await controllers.logs.init();
    }
  } catch (error) {
    pushFeedback("页面初始化失败", "danger");
  }

  startStatusPolling(controllers);
});
