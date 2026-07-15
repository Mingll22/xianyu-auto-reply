import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clipboard,
  ExternalLink,
  FilterX,
  ImageOff,
  PanelLeftClose,
  Search,
  SlidersHorizontal,
  X,
} from "lucide-react";
import { useNavigate, useSearchParams } from "react-router-dom";
import {
  getProductCatalogCategories,
  getProductCatalogHealth,
  getProductCatalogProduct,
  getProductCatalogProducts,
  type ProductCatalogCategory,
  type ProductCatalogFilters,
  type ProductCatalogHealth,
  type ProductCatalogItem,
  type ProductCatalogPage,
} from "@/api/agent";
import { getApiErrorMessage } from "@/utils/apiError";
import {
  AgentPageHeader,
  AgentPageShell,
  AgentSectionCard,
  AgentStatusTag,
  CompactEmpty,
  SafeErrorPanel,
  agentFieldClass,
  agentPrimaryButtonClass,
  agentSecondaryButtonClass,
} from "./AgentPageLayout";

const PAGE_SIZE = 20;
const text = (value: string | null | undefined) => value?.trim() || "未提供";
const stockLabel = (value: ProductCatalogItem["availability_state"]) =>
  value === "in_stock"
    ? "有库存"
    : value === "out_of_stock"
      ? "无库存"
      : "库存未确认";

function flattenCategories(
  rows: ProductCatalogCategory[],
  expanded: Set<string>,
  searchActive: boolean,
  depth = 0,
): Array<ProductCatalogCategory & { depth: number }> {
  return rows.flatMap((row) => [
    { ...row, depth },
    ...(searchActive || expanded.has(row.category_id)
      ? flattenCategories(row.children || [], expanded, searchActive, depth + 1)
      : []),
  ]);
}

export function ProductCatalogPage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const [health, setHealth] = useState<ProductCatalogHealth | null>(null);
  const [categories, setCategories] = useState<ProductCatalogCategory[]>([]);
  const [page, setPage] = useState<ProductCatalogPage | null>(null);
  const [detail, setDetail] = useState<ProductCatalogItem | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [categoryQuery, setCategoryQuery] = useState("");
  const [categoryCollapsed, setCategoryCollapsed] = useState(false);
  const [expandedCategories,setExpandedCategories]=useState<Set<string>>(()=>new Set());
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const filters = useMemo<ProductCatalogFilters>(
    () => ({
      q: searchParams.get("q") || "",
      category_re: searchParams.get("category_re") || "",
      brand: searchParams.get("brand") || "",
      usercode: searchParams.get("usercode") || "",
      fullname: searchParams.get("fullname") || "",
      category_typeid: searchParams.get("category_typeid") || "",
      include_children: searchParams.get("include_children") !== "false",
      only_in_stock: searchParams.get("only_in_stock") === "true",
      only_updated: searchParams.get("only_updated") === "true",
      updated_after: searchParams.get("updated_after") || "",
      sort: searchParams.get("sort") || "-updated_at",
      limit: PAGE_SIZE,
      offset: Math.max(0, Number(searchParams.get("offset") || 0) || 0),
    }),
    [searchParams],
  );

  const update = (next: Partial<ProductCatalogFilters>, resetOffset = true) => {
    const values = {
      ...filters,
      ...next,
      offset: resetOffset ? 0 : (next.offset ?? filters.offset),
    };
    const params = new URLSearchParams();
    Object.entries(values).forEach(([key, value]) => {
      if (
        value !== undefined &&
        value !== null &&
        value !== "" &&
        !(key === "include_children" && value === true) &&
        !(key === "only_in_stock" && value === false) &&
        !(key === "only_updated" && value === false) &&
        !(key === "limit" && value === PAGE_SIZE) &&
        !(key === "offset" && value === 0) &&
        !(key === "sort" && value === "-updated_at")
      )
        params.set(key, String(value));
    });
    setSearchParams(params, { replace: true });
  };

  const load = useCallback(async () => {
    try {
      setLoading(true);
      const [nextHealth, nextCategories, nextPage] = await Promise.all([
        getProductCatalogHealth(),
        getProductCatalogCategories(),
        getProductCatalogProducts(filters),
      ]);
      setHealth(nextHealth);
      setCategories(nextCategories.items);
      setPage(nextPage);
      setError(null);
    } catch (cause) {
      setError(
        getApiErrorMessage(
          cause,
          "商品库暂时不可用，请检查当前 Product Source。",
        ),
      );
    } finally {
      setLoading(false);
    }
  }, [filters]);

  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => {
    const refresh = () => {
      if (!document.hidden) void load();
    };
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      window.removeEventListener("focus", refresh);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [load]);
  const categoryRows = useMemo(
    () => flattenCategories(categories,expandedCategories,Boolean(categoryQuery.trim())),
    [categories,expandedCategories,categoryQuery],
  );
  const visibleCategories = useMemo(
    () =>
      categoryRows.filter(
        (row) =>
          !categoryQuery.trim() ||
          row.category_name
            .toLowerCase()
            .includes(categoryQuery.trim().toLowerCase()) ||
          row.category_id.includes(categoryQuery.trim()),
      ),
    [categoryQuery, categoryRows],
  );
  const quickBrands = useMemo(
    () =>
      [
        ...new Set(
          (page?.items || [])
            .map((item) => item.brand)
            .filter((value): value is string => Boolean(value)),
        ),
      ].slice(0, 6),
    [page?.items],
  );
  const openDetail = async (productId: string) => {
    try {
      setDetail(await getProductCatalogProduct(productId));
      setError(null);
    } catch (cause) {
      setError(getApiErrorMessage(cause, "商品详情加载失败"));
    }
  };
  const askInDebug = (item: ProductCatalogItem) => {
    navigate(
      `/admin/agent/debug?question=${encodeURIComponent(`${item.title}还有货吗？`)}`,
    );
  };
  const currentPage = Math.floor(Number(filters.offset || 0) / PAGE_SIZE) + 1;
  const totalPages = Math.max(1, Math.ceil((page?.total || 0) / PAGE_SIZE));

  return (
    <AgentPageShell>
      <AgentPageHeader
        eyebrow="商品能力"
        title="商品查询"
        description="分类、搜索与 Agent 商品工具复用当前用户的活动数据源和安全映射。"
        actions={
          <div className="flex items-center gap-4 text-xs">
            <span className="text-slate-500">
              数据源{" "}
              <strong className="text-slate-900">
                {health?.source.name || "未连接"}
              </strong>
            </span>
            <span className="text-slate-500">
              状态 <AgentStatusTag value={health?.status || "unconfigured"} />
            </span>
            <span className="text-slate-500">
              版本{" "}
              <strong className="text-slate-900">
                {health ? `v${health.source.version}` : "—"}
              </strong>
            </span>
          </div>
        }
      />
      {error && (
        <SafeErrorPanel
          title="商品查询未完成"
          detail={error}
          code="product_catalog_request_failed"
          action="检查商品数据源连接与映射后重试"
        />
      )}
      <div
        className={`grid min-h-[620px] gap-4 ${categoryCollapsed ? "grid-cols-[44px_minmax(0,1fr)]" : "grid-cols-[260px_minmax(0,1fr)]"}`}
      >
        <aside
          className="sticky top-0 h-[calc(100vh-190px)] overflow-hidden rounded-[9px] border border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-900"
          aria-label="商品分类树"
        >
          <div className="flex items-center justify-between border-b border-slate-200 p-2">
            <strong className={categoryCollapsed ? "sr-only" : "text-sm"}>
              商品分类
            </strong>
            <button
              type="button"
              className="rounded p-1.5 hover:bg-slate-100"
              onClick={() => setCategoryCollapsed((value) => !value)}
              aria-label={categoryCollapsed ? "展开分类树" : "折叠分类树"}
              aria-expanded={!categoryCollapsed}
            >
              <PanelLeftClose
                className={categoryCollapsed ? "rotate-180" : ""}
                size={16}
              />
            </button>
          </div>
          {!categoryCollapsed && (
            <>
              <div className="relative p-2">
                <Search
                  className="absolute left-5 top-1/2 -translate-y-1/2 text-slate-400"
                  size={14}
                />
                <input
                  id="agent-category-search"
                  name="category_search"
                  aria-label="搜索分类"
                  className={`${agentFieldClass} mt-0 py-1.5 pl-8 text-xs`}
                  value={categoryQuery}
                  onChange={(event) => setCategoryQuery(event.target.value)}
                  placeholder="搜索分类"
                />
              </div>
              <div className="h-[calc(100%-92px)] overflow-y-auto px-2 pb-3">
                <button
                  type="button"
                  className={`w-full rounded px-2 py-2 text-left text-sm ${!filters.category_typeid ? "bg-emerald-50 font-semibold text-emerald-800" : "hover:bg-slate-50"}`}
                  onClick={() => update({ category_typeid: "" })}
                >
                  全部分类
                </button>
                {visibleCategories.map((row) => (
                  <div
                    key={row.category_id}
                    className={`flex w-full items-center rounded text-sm ${filters.category_typeid === row.category_id ? "bg-emerald-50 font-semibold text-emerald-800" : "hover:bg-slate-50"}`}
                    style={{
                      paddingLeft: `${8 + Math.min(row.depth, 5) * 14}px`,
                    }}
                  >
                    {row.children?.length ? <button type="button" className="p-1" aria-label={`${expandedCategories.has(row.category_id)?'折叠':'展开'} ${row.category_name}`} onClick={()=>setExpandedCategories((current)=>{const next=new Set(current);if(next.has(row.category_id))next.delete(row.category_id);else next.add(row.category_id);return next})}><ChevronRight className={expandedCategories.has(row.category_id)?'rotate-90':''} size={13}/></button>:<span className="w-[21px]"/>}
                    <button type="button" className="flex min-w-0 flex-1 items-center justify-between py-1.5 pr-2 text-left" onClick={() => update({ category_typeid: row.category_id })}><span className="truncate">{row.category_name}</span><span className="text-[10px] text-slate-400">{row.child_count}</span></button>
                  </div>
                ))}
              </div>
            </>
          )}
        </aside>
        <div className="min-w-0 space-y-0">
          <AgentSectionCard className="rounded-b-none border-b-0 p-4">
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative min-w-[280px] flex-1">
                <Search
                  className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400"
                  size={16}
                />
                <input
                  id="agent-product-search"
                  name="q"
                  aria-label="搜索商品"
                  className={`${agentFieldClass} mt-0 pl-9`}
                  value={String(filters.q || "")}
                  onChange={(event) => update({ q: event.target.value })}
                  placeholder="搜索商品标题、品牌或型号"
                />
              </div>
              <button
                type="button"
                className={agentPrimaryButtonClass}
                onClick={() => void load()}
              >
                <Search size={15} />
                搜索
              </button>
              <label className="flex items-center gap-2 px-2 text-sm">
                <input
                  id="agent-only-in-stock"
                  name="only_in_stock"
                  type="checkbox"
                  checked={Boolean(filters.only_in_stock)}
                  onChange={(event) =>
                    update({ only_in_stock: event.target.checked })
                  }
                />
                仅有库存
              </label>
              <select
                id="agent-product-sort"
                name="sort"
                aria-label="排序"
                className={`${agentFieldClass} mt-0 w-36`}
                value={String(filters.sort || "-updated_at")}
                onChange={(event) => update({ sort: event.target.value })}
              >
                <option value="-updated_at">最近更新</option>
                <option value="updated_at">最早更新</option>
                <option value="fullname">名称升序</option>
                <option value="-fullname">名称降序</option>
              </select>
              <button
                type="button"
                className={agentSecondaryButtonClass}
                aria-expanded={advancedOpen}
                onClick={() => setAdvancedOpen((value) => !value)}
              >
                <SlidersHorizontal size={15} />
                高级筛选
                <ChevronDown size={13} />
              </button>
            </div>
            {quickBrands.length > 0 && (
              <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
                <span className="text-slate-500">品牌</span>
                {quickBrands.map((brand) => (
                  <button
                    type="button"
                    key={brand}
                    className={`rounded px-2 py-1 ${filters.brand === brand ? "bg-emerald-100 font-semibold text-emerald-800" : "bg-slate-100 text-slate-700 hover:bg-slate-200"}`}
                    onClick={() =>
                      update({ brand: filters.brand === brand ? "" : brand })
                    }
                  >
                    {brand}
                  </button>
                ))}
              </div>
            )}
            {advancedOpen && (
              <div className="mt-4 grid gap-3 border-t border-slate-200 pt-4 md:grid-cols-2 xl:grid-cols-4">
                <label className="text-sm font-medium">
                  完整名称
                  <input
                    name="fullname"
                    className={agentFieldClass}
                    value={String(filters.fullname || "")}
                    onChange={(event) =>
                      update({ fullname: event.target.value })
                    }
                  />
                </label>
                <label className="text-sm font-medium">
                  分类文本
                  <input
                    name="category_re"
                    className={agentFieldClass}
                    value={String(filters.category_re || "")}
                    onChange={(event) =>
                      update({ category_re: event.target.value })
                    }
                  />
                </label>
                <label className="text-sm font-medium">
                  SKU / usercode
                  <input
                    name="usercode"
                    className={agentFieldClass}
                    value={String(filters.usercode || "")}
                    onChange={(event) =>
                      update({ usercode: event.target.value })
                    }
                  />
                </label>
                <label className="text-sm font-medium">
                  更新时间
                  <input
                    name="updated_after"
                    className={agentFieldClass}
                    type="datetime-local"
                    value={String(filters.updated_after || "")}
                    onChange={(event) =>
                      update({ updated_after: event.target.value })
                    }
                  />
                </label>
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={Boolean(filters.include_children)}
                    onChange={(event) =>
                      update({ include_children: event.target.checked })
                    }
                  />
                  包含子分类
                </label>
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={Boolean(filters.only_updated)}
                    onChange={(event) =>
                      update({ only_updated: event.target.checked })
                    }
                  />
                  仅最近更新
                </label>
                <button
                  type="button"
                  className={agentSecondaryButtonClass}
                  onClick={() => setSearchParams({}, { replace: true })}
                >
                  <FilterX size={15} />
                  重置筛选
                </button>
              </div>
            )}
          </AgentSectionCard>
          <AgentSectionCard className="overflow-hidden rounded-t-none p-0">
            {page?.items.length ? (
              <div>
                <table className="w-full min-w-[840px] text-sm">
                  <thead className="bg-slate-50 text-left text-xs text-slate-500 dark:bg-slate-950/35 dark:text-slate-300">
                    <tr>
                      {[
                        "商品",
                        "SKU",
                        "分类",
                        "库存",
                        "更新时间",
                        "操作",
                      ].map((label) => (
                        <th className="px-5 py-3 font-semibold" key={label}>
                          {label}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {page.items.map((item) => (
                      <tr
                        className="border-t border-slate-100 dark:border-slate-700"
                        key={item.product_id}
                      >
                        <td className="px-5 py-4">
                          <div className="flex items-center gap-3">
                            <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-slate-100 text-slate-400 dark:bg-slate-800">
                              {item.image_available ? (
                                <Check size={16} />
                              ) : (
                                <ImageOff size={16} />
                              )}
                            </div>
                            <div className="max-w-[360px]">
                              <p className="font-semibold">{item.display_name || item.title}</p>
                              <p className="mt-1 truncate font-mono text-[11px] text-slate-400">
                                {item.product_id}
                              </p>
                            </div>
                          </div>
                        </td>
                        <td className="px-5 py-4 font-mono text-xs">
                          {text(item.sku)}
                        </td>
                        <td className="max-w-[220px] px-5 py-4">
                          <p className="truncate">{text(item.category_name)}</p>
                          <p className="mt-1 truncate text-xs text-slate-500 dark:text-slate-300">
                            {text(item.category_path)}
                          </p>
                        </td>
                        <td className="px-5 py-4">
                          <AgentStatusTag value={item.availability_state} />
                          <p className="mt-1 text-xs text-slate-500 dark:text-slate-300">
                            {stockLabel(item.availability_state)}
                          </p>
                        </td>
                        <td className="px-5 py-4 text-xs">
                          {item.updated_at
                            ? new Date(item.updated_at).toLocaleString()
                            : "未提供"}
                        </td>
                        <td className="px-5 py-4">
                          <div className="flex gap-3">
                            <button
                              type="button"
                              className="font-semibold text-emerald-700 dark:text-emerald-300"
                              onClick={() => void openDetail(item.product_id)}
                            >
                              详情
                            </button>
                            <button
                              type="button"
                              className="font-semibold text-sky-700 dark:text-sky-300"
                              onClick={() => askInDebug(item)}
                            >
                              在调试台询问
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              !loading && (
                <div className="p-6">
                  <CompactEmpty
                    title="没有匹配商品"
                    description="调整关键词、分类或库存筛选；不会用虚构商品补全结果。"
                  />
                </div>
              )
            )}
            <div className="flex items-center justify-between border-t border-slate-200 px-5 py-4 dark:border-slate-700">
              <span className="text-xs text-slate-500 dark:text-slate-300">
                共 {page?.total ?? 0} 条 · 第 {Math.floor(Number(filters.offset || 0) / PAGE_SIZE) + 1} / {Math.max(1,Math.ceil((page?.total||0)/PAGE_SIZE))} 页
              </span>
              <div className="flex gap-2">
                <button
                  type="button"
                  className={agentSecondaryButtonClass}
                  disabled={!filters.offset}
                  onClick={() =>
                    update(
                      {
                        offset: Math.max(
                          0,
                          Number(filters.offset || 0) - PAGE_SIZE,
                        ),
                      },
                      false,
                    )
                  }
                >
                  <ChevronLeft size={15} />
                  上一页
                </button>
                {currentPage > 2 && <button type="button" className={agentSecondaryButtonClass} onClick={()=>update({offset:0},false)}>1</button>}
                {currentPage > 3 && <span className="px-1 py-2 text-slate-400">…</span>}
                <span className="rounded-lg bg-slate-900 px-3 py-2 text-sm font-semibold text-white">{currentPage}</span>
                {currentPage < totalPages - 2 && <span className="px-1 py-2 text-slate-400">…</span>}
                {currentPage < totalPages - 1 && <button type="button" className={agentSecondaryButtonClass} onClick={()=>update({offset:(totalPages-1)*PAGE_SIZE},false)}>{totalPages}</button>}
                <button
                  type="button"
                  className={agentSecondaryButtonClass}
                  disabled={!page?.has_more}
                  onClick={() =>
                    update(
                      { offset: Number(filters.offset || 0) + PAGE_SIZE },
                      false,
                    )
                  }
                >
                  下一页
                  <ChevronRight size={15} />
                </button>
              </div>
            </div>
          </AgentSectionCard>
        </div>
      </div>
      {detail && (
        <div
          className="fixed inset-0 z-50 flex justify-end bg-slate-950/45"
          role="dialog"
          aria-modal="true"
          aria-label="商品详情"
        >
          <aside className="flex h-full w-full max-w-2xl flex-col bg-white shadow-2xl dark:bg-slate-950">
            <header className="flex items-start justify-between border-b border-slate-200 p-5 dark:border-slate-800">
              <div>
                <p className="text-xs font-semibold uppercase tracking-[.14em] text-emerald-700 dark:text-emerald-300">
                  安全商品详情
                </p>
                <h2 className="mt-1 text-lg font-semibold">{detail.title}</h2>
              </div>
              <button
                type="button"
                className="rounded-lg p-2 hover:bg-slate-100 dark:hover:bg-slate-800"
                onClick={() => setDetail(null)}
                aria-label="关闭商品详情"
              >
                <X size={18} />
              </button>
            </header>
            <div className="min-h-0 flex-1 overflow-y-auto p-5">
              <dl className="grid gap-3 sm:grid-cols-2">
                {[
                  ["Product ID", detail.product_id],
                  ["品牌", text(detail.brand)],
                  ["型号", text(detail.model)],
                  ["SKU", text(detail.sku)],
                  ["分类", text(detail.category_path)],
                  ["库存状态", stockLabel(detail.availability_state)],
                  ["规格", text(detail.specification)],
                  [
                    "更新时间",
                    detail.updated_at
                      ? new Date(detail.updated_at).toLocaleString()
                      : "未提供",
                  ],
                ].map(([label, value]) => (
                  <div
                    className="rounded-lg bg-slate-50 p-3 dark:bg-slate-900"
                    key={label}
                  >
                    <dt className="text-xs text-slate-500 dark:text-slate-300">
                      {label}
                    </dt>
                    <dd className="mt-1 break-words font-medium">{value}</dd>
                  </div>
                ))}
              </dl>
              <div className="mt-4 rounded-lg border border-slate-200 p-4 dark:border-slate-700">
                <p className="text-xs text-slate-500 dark:text-slate-300">
                  安全描述
                </p>
                <p className="mt-2 whitespace-pre-wrap text-sm leading-6">
                  {text(detail.description)}
                </p>
              </div>
              <div className="mt-5 flex flex-wrap gap-2">
                <button
                  type="button"
                  className={agentSecondaryButtonClass}
                  onClick={() =>
                    void navigator.clipboard
                      .writeText(detail.product_id)
                      .then(() => {
                        setCopied(true);
                        window.setTimeout(() => setCopied(false), 1200);
                      })
                  }
                >
                  <Clipboard size={15} />
                  {copied ? "已复制" : "复制 Product ID"}
                </button>
                <button
                  type="button"
                  className={agentPrimaryButtonClass}
                  onClick={() => askInDebug(detail)}
                >
                  <ExternalLink size={15} />在 Agent 调试中询问
                </button>
              </div>
            </div>
          </aside>
        </div>
      )}
    </AgentPageShell>
  );
}
