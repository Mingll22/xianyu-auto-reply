import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Check,
  ChevronDown,
  ChevronRight,
  Clipboard,
  ExternalLink,
  FilterX,
  PanelLeftClose,
  PanelLeftOpen,
  PackageSearch,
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
  AgentPagination,
  AgentPageShell,
  AgentSectionCard,
  AgentStatusTag,
  CompactEmpty,
  SafeErrorPanel,
  agentFieldClass,
  agentPrimaryButtonClass,
  agentSecondaryButtonClass,
} from "./AgentPageLayout";

const PAGE_SIZE = 50;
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
  const [productQuery, setProductQuery] = useState(
    () => searchParams.get("q") || "",
  );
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
      category_typeid: searchParams.get("category_typeid") || "00000",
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
        && !(key === "category_typeid" && value === "00000")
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
    setProductQuery(String(filters.q || ""));
  }, [filters.q]);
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
  const categoryRoots = useMemo(
    () => categories.flatMap((row) =>
      row.category_id === "00000" || row.category_name === "全部分类"
        ? row.children || []
        : [row],
    ),
    [categories],
  );
  const categoryRows = useMemo(
    () => flattenCategories(categoryRoots,expandedCategories,Boolean(categoryQuery.trim())),
    [categoryRoots,expandedCategories,categoryQuery],
  );
  const visibleCategories = useMemo(
    () =>
      categoryRows.filter((row) => {
        if (row.category_id === "00000" || row.category_name === "全部分类") return false;
        const query = categoryQuery.trim().toLowerCase();
        return !query || row.category_name.toLowerCase().includes(query) || row.category_id.includes(query);
      }),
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
    <AgentPageShell workspace>
      <div className="flex h-full min-h-0 flex-col gap-4">
      <AgentPageHeader
        eyebrow="商品能力"
        title="商品查询"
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
        className={`grid min-h-0 flex-1 gap-4 ${categoryCollapsed ? "grid-cols-1" : "grid-cols-[280px_minmax(0,1fr)]"}`}
      >
        {!categoryCollapsed && (
        <aside
          className="h-full min-h-0 overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-700 dark:bg-slate-900"
          aria-label="商品分类树"
        >
          <div className="flex h-[58px] items-center gap-2 border-b border-slate-200 bg-slate-50/80 px-3 dark:border-slate-700 dark:bg-slate-900">
            <strong className="shrink-0 text-sm text-slate-900 dark:text-white">商品分类</strong>
            <label className="relative min-w-0 flex-1">
              <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-400" size={13}/>
              <input id="agent-category-search" name="category_search" aria-label="搜索分类" className="h-8 w-full rounded-lg border border-slate-200 bg-white pl-8 pr-2 text-xs outline-none transition focus:border-emerald-400 focus:ring-2 focus:ring-emerald-500/10 dark:border-slate-600 dark:bg-slate-950" value={categoryQuery} onChange={(event)=>setCategoryQuery(event.target.value)} placeholder="搜索"/>
            </label>
            <button
              type="button"
              className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-500 shadow-sm transition hover:border-slate-300 hover:text-slate-900"
              onClick={() => setCategoryCollapsed(true)}
              aria-label="折叠分类树"
              aria-expanded="true"
            >
              <PanelLeftClose size={15}/>
            </button>
          </div>
              <div className="h-[calc(100%-58px)] overflow-y-auto px-2 py-2">
                <button
                  type="button"
                  className={`mb-1 flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-left text-xs ${filters.category_typeid === "00000" ? "bg-emerald-50 font-semibold text-emerald-800 ring-1 ring-inset ring-emerald-100" : "text-slate-700 hover:bg-slate-50"}`}
                  onClick={() => update({ category_typeid: "00000" })}
                >
                  <span>全部分类</span><span className="rounded bg-white/70 px-1.5 py-0.5 text-[10px] text-slate-500">{page?.total ?? 0}</span>
                </button>
                {visibleCategories.map((row) => (
                  <div
                    key={row.category_id}
                    className={`flex w-full items-center rounded-lg text-xs ${filters.category_typeid === row.category_id ? "bg-emerald-50 font-semibold text-emerald-800 ring-1 ring-inset ring-emerald-100" : "text-slate-700 hover:bg-slate-50"}`}
                    style={{
                      paddingLeft: `${8 + Math.min(row.depth, 5) * 14}px`,
                    }}
                  >
                    {row.children?.length ? <button type="button" className="p-1" aria-label={`${expandedCategories.has(row.category_id)?'折叠':'展开'} ${row.category_name}`} onClick={()=>setExpandedCategories((current)=>{const next=new Set(current);if(next.has(row.category_id))next.delete(row.category_id);else next.add(row.category_id);return next})}><ChevronRight className={expandedCategories.has(row.category_id)?'rotate-90':''} size={13}/></button>:<span className="w-[21px]"/>}
                    <button type="button" className="flex min-w-0 flex-1 items-center justify-between py-2 pr-2 text-left" onClick={() => update({ category_typeid: row.category_id })}><span className="truncate">{row.category_name}</span><span className="ml-2 rounded-full bg-slate-100 px-1.5 py-0.5 text-[10px] tabular-nums text-slate-500" title={`当前分类及全部子分类共 ${row.subtree_product_count} 件商品`}>{row.subtree_product_count}</span></button>
                  </div>
                ))}
              </div>
        </aside>
        )}
        <div className="flex min-h-0 min-w-0 flex-col">
          <AgentSectionCard className="shrink-0 rounded-b-none border-b-0 p-3">
            <form
              className="flex flex-nowrap items-center gap-2 overflow-x-auto pb-1"
              onSubmit={(event) => {
                event.preventDefault();
                if (productQuery === String(filters.q || "")) void load();
                else update({ q: productQuery });
              }}
            >
              {categoryCollapsed && <button type="button" className="inline-flex h-10 shrink-0 items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 text-xs font-semibold text-slate-700 shadow-sm transition hover:border-emerald-300 hover:bg-emerald-50 hover:text-emerald-800" onClick={()=>setCategoryCollapsed(false)} aria-label="展开分类树" aria-expanded="false"><PanelLeftOpen size={15}/>商品分类</button>}
              <div className="relative min-w-[360px] flex-1">
                <Search
                  className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400"
                  size={16}
                />
                <input
                  id="agent-product-search"
                  name="q"
                  aria-label="搜索商品"
                  className={`${agentFieldClass} mt-0 pl-9`}
                  value={productQuery}
                  onChange={(event) => setProductQuery(event.target.value)}
                  placeholder="搜索商品标题、品牌或型号"
                />
              </div>
              <button
                type="submit"
                className={agentPrimaryButtonClass}
              >
                <Search size={15} />
                搜索
              </button>
              <label className={`flex h-10 shrink-0 cursor-pointer items-center gap-2 rounded-lg border px-3 text-sm font-medium shadow-sm transition ${filters.only_in_stock?'border-emerald-300 bg-emerald-50 text-emerald-800':'border-slate-200 bg-white text-slate-700 hover:border-slate-300'}`}>
                <input
                  id="agent-only-in-stock"
                  name="only_in_stock"
                  type="checkbox"
                  className="sr-only"
                  checked={Boolean(filters.only_in_stock)}
                  onChange={(event) =>
                    update({ only_in_stock: event.target.checked })
                  }
                />
                <span className={`flex h-4 w-4 items-center justify-center rounded border ${filters.only_in_stock?'border-emerald-600 bg-emerald-600 text-white':'border-slate-300 bg-white'}`}>{filters.only_in_stock&&<Check size={11}/>}</span>
                仅有库存
              </label>
              <label className="flex h-10 shrink-0 items-center overflow-hidden rounded-lg border border-slate-200 bg-slate-50 text-sm font-medium text-slate-700"><span className="border-r border-slate-200 px-3 text-xs text-slate-500">排序</span><select id="agent-product-sort" name="sort" aria-label="排序" className="h-full border-0 bg-transparent px-3 font-semibold outline-none" value={String(filters.sort || "-updated_at")} onChange={(event) => update({ sort: event.target.value })}><option value="-updated_at">最新更新</option><option value="updated_at">最早更新</option><option value="fullname">名称升序</option><option value="-fullname">名称降序</option></select></label>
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
            </form>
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
          <AgentSectionCard className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-t-none p-0">
            {page?.items.length ? (
              <div className="min-h-0 flex-1 overflow-auto">
                <table className="w-full min-w-[1180px] table-fixed text-[12px]">
                  <thead className="sticky top-0 z-10 bg-slate-50 text-left text-xs text-slate-500 shadow-[0_1px_0_rgba(148,163,184,.25)] dark:bg-slate-950 dark:text-slate-300">
                    <tr>
                      {[
                        "商品名称",
                        "SKU",
                        "分类 / 品牌",
                        "单位",
                        "库存",
                        "批发价格",
                        "更新时间",
                        "操作",
                      ].map((label,index) => (
                        <th className={`px-3 py-2.5 font-semibold ${index===0?'w-[28%]':index===1?'w-[12%]':index===2?'w-[17%]':index===3?'w-[6%]':index===4?'w-[7%]':index===5?'w-[9%]':index===6?'w-[11%]':'w-[10%]'}`} key={label}>
                          {label}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {page.items.map((item) => (
                      <tr
                        className="border-t border-slate-100 transition hover:bg-emerald-50/30 dark:border-slate-700 dark:hover:bg-emerald-950/10"
                        key={item.product_id}
                      >
                        <td className="px-3 py-2.5">
                          <div className="flex min-w-0 items-center gap-2.5">
                            <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-emerald-50 text-emerald-700"><PackageSearch size={14}/></span>
                            <div className="min-w-0">
                              <p className="truncate font-semibold text-slate-900" title={item.display_name || item.title}>{item.display_name || item.title}</p>
                              <p className="mt-0.5 truncate font-mono text-[10px] text-slate-400">
                                {item.product_id}
                              </p>
                            </div>
                          </div>
                        </td>
                        <td className="truncate px-3 py-2.5 font-mono text-[11px]" title={text(item.sku)}>
                          {text(item.sku)}
                        </td>
                        <td className="px-3 py-2.5">
                          <p className="truncate font-medium text-slate-800" title={text(item.category_name)}>{text(item.category_name)}</p>
                          <p className="mt-0.5 truncate text-[10px] text-slate-400">{item.brand || "品牌未提供"}</p>
                        </td>
                        <td className="px-3 py-2.5 text-slate-600">{item.unit || "—"}</td>
                        <td className="px-3 py-2.5">
                          <strong className={`inline-flex min-w-10 justify-center rounded-md px-2 py-1 tabular-nums ${item.stock_quantity&&item.stock_quantity>0?'bg-emerald-50 text-emerald-800':'bg-slate-100 text-slate-500'}`}>{item.stock_quantity == null ? "—" : Number.isInteger(item.stock_quantity)?item.stock_quantity:item.stock_quantity.toFixed(2)}</strong>
                        </td>
                        <td className="px-3 py-2.5 font-semibold tabular-nums text-slate-900">{item.wholesale_price_yuan == null ? "—" : `¥${item.wholesale_price_yuan}`}</td>
                        <td className="px-3 py-2.5 text-[11px] text-slate-500">
                          {item.updated_at
                            ? new Date(item.updated_at).toLocaleString()
                            : "未提供"}
                        </td>
                        <td className="px-3 py-2.5">
                          <div className="flex items-center gap-1.5 whitespace-nowrap">
                            <button
                              type="button"
                              className="rounded-md border border-slate-200 bg-white px-2 py-1 text-[11px] font-semibold text-slate-700 shadow-sm hover:border-emerald-300 hover:text-emerald-700"
                              onClick={() => void openDetail(item.product_id)}
                            >
                              详情
                            </button>
                            <button
                              type="button"
                              className="rounded-md border border-sky-200 bg-sky-50 px-2 py-1 text-[11px] font-semibold text-sky-700 hover:bg-sky-100"
                              onClick={() => askInDebug(item)}
                            >
                              调试询问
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
                <div className="min-h-0 flex-1 p-6">
                  <CompactEmpty
                    title="没有匹配商品"
                    description="调整关键词、分类或库存筛选；不会用虚构商品补全结果。"
                  />
                </div>
              )
            )}
            <div className="flex shrink-0 items-center justify-between border-t border-slate-200 bg-white px-5 py-3 dark:border-slate-700 dark:bg-slate-900">
              <span className="text-xs text-slate-500 dark:text-slate-300">
                共 {page?.total ?? 0} 条 · 第 {Math.floor(Number(filters.offset || 0) / PAGE_SIZE) + 1} / {Math.max(1,Math.ceil((page?.total||0)/PAGE_SIZE))} 页
              </span>
              <AgentPagination currentPage={currentPage} totalPages={totalPages} onPageChange={(nextPage)=>update({offset:(nextPage-1)*PAGE_SIZE},false)}/>
            </div>
          </AgentSectionCard>
        </div>
      </div>
      </div>
      {detail && (
        <div
          className="agent-drawer-backdrop fixed inset-0 z-50 flex justify-end bg-slate-950/45"
          role="dialog"
          aria-modal="true"
          aria-label="商品详情"
          onMouseDown={(event) => { if (event.target === event.currentTarget) setDetail(null); }}
        >
          <aside className="agent-drawer-panel-right flex h-full w-full max-w-2xl flex-col bg-white shadow-2xl dark:bg-slate-950">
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
              <dl className="divide-y divide-slate-200 border-y border-slate-200 dark:divide-slate-800 dark:border-slate-800">
                {[
                  ["Product ID", detail.product_id],
                  ["品牌", text(detail.brand)],
                  ["型号", text(detail.model)],
                  ["SKU", text(detail.sku)],
                  ["分类", text(detail.category_path)],
                  ["库存状态", stockLabel(detail.availability_state)],
                  ["库存数量", detail.stock_quantity == null ? "未提供" : `${detail.stock_quantity}${detail.unit || ""}`],
                  ["批发价格", detail.wholesale_price_yuan == null ? "未映射" : `¥${detail.wholesale_price_yuan}`],
                  ["规格", text(detail.specification)],
                  [
                    "更新时间",
                    detail.updated_at
                      ? new Date(detail.updated_at).toLocaleString()
                      : "未提供",
                  ],
                ].map(([label, value]) => (
                  <div
                    className="grid grid-cols-[minmax(120px,.34fr)_minmax(0,1fr)] items-baseline gap-4 py-3"
                    key={label}
                  >
                    <dt className="text-xs font-medium text-slate-500 dark:text-slate-300">
                      {label}
                    </dt>
                    <dd className="break-words text-[15px] font-bold text-slate-950 dark:text-white">{value}</dd>
                  </div>
                ))}
              </dl>
              <div className="mt-4 grid grid-cols-[minmax(120px,.34fr)_minmax(0,1fr)] gap-4 border-y border-slate-200 py-3 dark:border-slate-700">
                <p className="text-xs font-medium text-slate-500 dark:text-slate-300">商品描述</p>
                <p className="whitespace-pre-wrap text-[15px] font-semibold leading-6 text-slate-950 dark:text-white">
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
