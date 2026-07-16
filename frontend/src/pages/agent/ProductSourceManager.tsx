import { useCallback, useEffect, useState } from "react";
import {
  ChevronRight,
  Plus,
  Power,
  Save,
  TestTube2,
  Trash2,
  X,
} from "lucide-react";
import {
  activateProductSource,
  createProductSource,
  deleteProductSource,
  disableProductSource,
  enableProductSource,
  getAgentToolGroups,
  getProductSources,
  testProductSource,
  updateAgentToolDefinition,
  updateProductSource,
  type AgentToolDefinition,
  type AgentToolGroup,
  type ProductSource,
  type ProductSourceInput,
  type ProductSourceTestResult,
} from "@/api/agent";
import { getApiErrorMessage } from "@/utils/apiError";
import {
  AgentSectionCard,
  AgentStatusTag,
  SafeErrorPanel,
  agentFieldClass,
  agentPrimaryButtonClass,
  agentSecondaryButtonClass,
} from "./AgentPageLayout";
import { SafeJsonViewer } from "./SafeJsonViewer";

type Capability = "categories" | "search" | "detail";
type ParameterMapping = Record<Capability, Record<string, string>>;
type ResponseMapping = Record<
  Capability,
  {
    items_path: string;
    children_path?: string;
    total_path?: string;
    limit_path?: string;
    offset_path?: string;
    has_more_path?: string;
    fields: Record<string, string>;
  }
>;

type JsonSchemaField = {
  type?: string;
  anyOf?: Array<{ type?: string }>;
  description?: string;
  default?: unknown;
  examples?: unknown[];
  enum?: unknown[];
  minimum?: number;
  maximum?: number;
  minLength?: number;
  maxLength?: number;
  pattern?: string;
  items?: { type?: string; $ref?: string };
  $ref?: string;
};

function schemaType(field: JsonSchemaField) {
  if (field.type === "array") return `array<${field.items?.type || "object"}>`;
  if (field.type) return field.type;
  const values = field.anyOf?.map((item) => item.type).filter(Boolean);
  return values?.join(" | ") || (field.$ref ? "object" : "unknown");
}

function schemaRange(field: JsonSchemaField) {
  if (field.enum?.length) return field.enum.join(" / ");
  const parts = [
    field.minimum == null ? null : `min ${field.minimum}`,
    field.maximum == null ? null : `max ${field.maximum}`,
    field.minLength == null ? null : `minLength ${field.minLength}`,
    field.maxLength == null ? null : `maxLength ${field.maxLength}`,
    field.pattern ? `pattern ${field.pattern}` : null,
  ].filter(Boolean);
  return parts.join(" · ") || "—";
}

function SchemaFieldTable({schema,modelVisible,debugVisible,input=false}:{schema:Record<string,unknown>;modelVisible:string[];debugVisible:string[];input?:boolean}) {
  const properties = (schema.properties || {}) as Record<string, JsonSchemaField>;
  const required = new Set(Array.isArray(schema.required) ? schema.required.map(String) : []);
  const rows = Object.entries(properties);
  if (!rows.length) return <p className="text-sm text-slate-500">此工具没有输入字段。</p>;
  return <div className="overflow-x-auto rounded-xl border border-slate-200"><table className="w-full min-w-[920px] text-left text-sm"><thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-500"><tr>{["字段名","类型","必填","默认值","字段含义","示例","枚举 / 范围","模型可见","Debug 可见"].map((label)=><th key={label} className="px-3 py-2">{label}</th>)}</tr></thead><tbody className="divide-y divide-slate-100">{rows.map(([name,field])=><tr key={name} className="align-top"><td className="px-3 py-3 font-mono font-semibold text-slate-900">{name}</td><td className="px-3 py-3">{schemaType(field)}</td><td className="px-3 py-3">{required.has(name)?"是":"否"}</td><td className="px-3 py-3">{field.default == null?"—":String(field.default)}</td><td className="max-w-72 px-3 py-3 text-slate-700">{field.description||"—"}</td><td className="px-3 py-3">{field.examples?.length?field.examples.map(String).join(" / "):"—"}</td><td className="max-w-56 px-3 py-3 text-xs">{schemaRange(field)}</td><td className="px-3 py-3">{input||modelVisible.includes(name)?"是":"否"}</td><td className="px-3 py-3">{input||debugVisible.includes(name)?"是":"否"}</td></tr>)}</tbody></table></div>;
}

const defaultParameters: ParameterMapping = {
  categories: {},
  search: {
    query: "q",
    category_re: "category_re",
    brand: "brand",
    usercode: "usercode",
    fullname: "fullname",
    category_id: "category_typeid",
    include_children: "include_children",
    only_in_stock: "only_in_stock",
    only_updated: "only_updated",
    updated_after: "updated_after",
    sort: "sort",
    limit: "limit",
    offset: "offset",
  },
  detail: { product_id: "product_id" },
};
const defaultResponseMapping: ResponseMapping = {
  categories: {
    items_path: "items",
    children_path: "children",
    fields: {
      category_id: "typeid",
      name: "text",
      path: "path",
      parent_id: "partypeid",
      level: "level",
      direct_product_count: "direct_product_count",
      subtree_product_count: "subtree_product_count",
    },
  },
  search: {
    items_path: "items",
    total_path: "total",
    limit_path: "limit",
    offset_path: "offset",
    has_more_path: "has_next",
    fields: {
      product_id: "id",
      title: "fullname",
      brand: "brandname",
      sku: "usercode",
      model_or_sku: "usercode",
      category_id: "typeid",
      category_path: "matched_category_path_display",
      specification: "standard",
      image_available: "pic_url",
      availability_state: "qty",
      stock_quantity: "qty",
      unit: "ptypeunit",
      updated_at: "modifiedtime_iso",
    },
  },
  detail: {
    items_path: "",
    fields: {
      product_id: "id",
      title: "fullname",
      brand: "brandname",
      sku: "usercode",
      model_or_sku: "usercode",
      category_id: "typeid",
      category_path: "matched_category_path_display",
      specification: "standard",
      image_available: "pic_url",
      availability_state: "qty",
      stock_quantity: "qty",
      unit: "ptypeunit",
      updated_at: "modifiedtime_iso",
    },
  },
};
const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value)) as T;
const blank = (): ProductSourceInput => ({
  name: "真实库存商品库",
  source_type: "http_product_v1",
  base_url: "http://host.docker.internal:18080",
  enabled: false,
  categories_endpoint: "/api/categories/tree",
  search_endpoint: "/api/products",
  detail_endpoint: "/api/products/{product_id}",
  parameter_mapping_json: clone(defaultParameters),
  response_mapping_json: clone(defaultResponseMapping),
  protected_price_mapping_json: { cost_price: "recprice" },
  authentication_type: "none",
  credential_reference: null,
  timeout_seconds: 8,
});

export function ProductSourceManager() {
  const [items, setItems] = useState<ProductSource[]>([]);
  const [groups, setGroups] = useState<AgentToolGroup[]>([]);
  const [selectedSourceId, setSelectedSourceId] = useState<number | null>(null);
  const [selectedTool, setSelectedTool] = useState<AgentToolDefinition | null>(
    null,
  );
  const [toolTab,setToolTab]=useState<'basic'|'input'|'output'|'mapping'|'test'>('basic');
  const [editing, setEditing] = useState<ProductSource | null | "new">(null);
  const [form, setForm] = useState<ProductSourceInput>(blank);
  const [parameters, setParameters] = useState<ParameterMapping>(
    clone(defaultParameters),
  );
  const [responses, setResponses] = useState<ResponseMapping>(
    clone(defaultResponseMapping),
  );
  const [protectedPrices, setProtectedPrices] = useState<
    Record<string, string>
  >({ cost_price: "recprice" });
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [result, setResult] = useState<ProductSourceTestResult | null>(null);
  const [probeQuery, setProbeQuery] = useState("V3");
  const [probeProductId, setProbeProductId] = useState("");
  const load = useCallback(async () => {
    try {
      const [nextItems, nextGroups] = await Promise.all([
        getProductSources(),
        getAgentToolGroups(),
      ]);
      setItems(nextItems);
      setGroups(nextGroups);
      setSelectedSourceId(
        (current) =>
          current ||
          nextItems.find((item) => item.active)?.id ||
          nextItems[0]?.id ||
          null,
      );
      setError(null);
    } catch (cause) {
      setError(getApiErrorMessage(cause, "无法读取商品数据源"));
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  const open = (item?: ProductSource) => {
    const next = item
      ? {
          name: item.name,
          source_type: "http_product_v1" as const,
          base_url: item.base_url,
          enabled: item.enabled,
          categories_endpoint: item.categories_endpoint,
          search_endpoint: item.search_endpoint,
          detail_endpoint: item.detail_endpoint,
          parameter_mapping_json: item.parameter_mapping_json,
          response_mapping_json: item.response_mapping_json,
          protected_price_mapping_json: item.protected_price_mapping_json || {},
          authentication_type: item.authentication_type,
          credential_reference: null,
          timeout_seconds: item.timeout_seconds,
        }
      : blank();
    setForm(next);
    setParameters(clone(next.parameter_mapping_json) as ParameterMapping);
    setResponses(clone(next.response_mapping_json) as ResponseMapping);
    setProtectedPrices(
      clone(next.protected_price_mapping_json || {}) as Record<string, string>,
    );
    setResult(null);
    setEditing(item || "new");
  };
  const save = async () => {
    try {
      const compactResponses = Object.fromEntries(
        Object.entries(responses).map(([capability, mapping]) => [
          capability,
          {
            ...mapping,
            fields: Object.fromEntries(
              Object.entries(mapping.fields).filter(
                ([, path]) => path.trim().length > 0,
              ),
            ),
          },
        ]),
      ) as ResponseMapping;
      const payload = {
        ...form,
        parameter_mapping_json: parameters,
        response_mapping_json: compactResponses,
        protected_price_mapping_json: protectedPrices,
      };
      if (editing === "new") await createProductSource(payload);
      else if (editing) await updateProductSource(editing.id, payload);
      setEditing(null);
      setNotice("数据源已保存；默认不会自动启用或激活。");
      await load();
    } catch (cause) {
      setError(
        getApiErrorMessage(cause, "保存失败；请检查 Endpoint 与安全字段映射。"),
      );
    }
  };
  const test = async (
    source: ProductSource,
    capability: "connection" | Capability | "protected_price",
  ) => {
    try {
      const next = await testProductSource(source.id, capability, {
        query: probeQuery,
        product_id: probeProductId || undefined,
      });
      setResult(next);
      const firstId = next.sample[0]?.product_id;
      if (capability === "search" && typeof firstId === "string")
        setProbeProductId(firstId);
      setNotice(
        next.success
          ? `${capability} 测试成功，返回安全样例。`
          : `测试失败：${next.error_code || "source_unavailable"}`,
      );
      await load();
    } catch (cause) {
      setError(getApiErrorMessage(cause, "测试失败"));
    }
  };
  const action = async (
    kind: "activate" | "toggle" | "delete",
    source: ProductSource,
  ) => {
    try {
      if (kind === "activate") await activateProductSource(source.id);
      else if (kind === "toggle")
        source.enabled
          ? await disableProductSource(source.id)
          : await enableProductSource(source.id);
      else {
        if (!window.confirm("删除该数据源？激活状态必须先解除。")) return;
        await deleteProductSource(source.id);
      }
      await load();
    } catch (cause) {
      setError(getApiErrorMessage(cause, "操作未完成"));
    }
  };
  const selectedSource =
    items.find((item) => item.id === selectedSourceId) || null;
  const selectedGroup =
    groups.find((group) => group.provider_source_id === selectedSourceId) ||
    null;
  const saveTool = async () => {
    if (!selectedTool || !selectedGroup) return;
    try {
      await updateAgentToolDefinition(selectedGroup.id, selectedTool.id, {
        display_name: selectedTool.display_name,
        description: selectedTool.description,
        read_only: true,
        method: "GET",
        path_template: selectedTool.path_template,
        parameter_mapping_json: selectedTool.parameter_mapping_json,
        response_mapping_json: selectedTool.response_mapping_json,
        safe_output_schema_json: selectedTool.safe_output_schema_json,
        timeout_seconds: selectedTool.timeout_seconds,
        enabled: selectedTool.enabled,
      });
      setSelectedTool(null);
      setNotice("工具定义已保存，数据源与 Runtime 已自动刷新。");
      await load();
    } catch (cause) {
      setError(getApiErrorMessage(cause, "工具定义保存失败"));
    }
  };

  return (
    <div className="space-y-4">
      <AgentSectionCard className="overflow-hidden p-0">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 p-5 dark:border-slate-700">
          <h2 className="font-semibold text-slate-950 dark:text-white">
            数据源
          </h2>
          <button
            type="button"
            className={agentPrimaryButtonClass}
            onClick={() => open()}
          >
            <Plus size={16} />
            新增数据源
          </button>
        </div>
        {error && (
          <div className="p-5 pb-0">
            <SafeErrorPanel
              title="商品数据源操作未完成"
              detail={error}
              code="product_source_request_failed"
            />
          </div>
        )}
        {notice && (
          <p className="mx-5 mt-4 rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-900 dark:bg-emerald-950/35 dark:text-emerald-100">
            {notice}
          </p>
        )}
        <div className="grid gap-3 border-b border-slate-200 p-5 md:grid-cols-2 dark:border-slate-700">
          <label className="text-sm font-medium">
            健康测试关键词
            <input
              id="agent-source-health-query"
              name="source_health_query"
              className={agentFieldClass}
              value={probeQuery}
              onChange={(event) => setProbeQuery(event.target.value)}
              placeholder="例如 V3"
            />
          </label>
          <label className="text-sm font-medium">
            详情测试 Product ID
            <input
              id="agent-source-health-product-id"
              name="source_health_product_id"
              className={agentFieldClass}
              value={probeProductId}
              onChange={(event) => setProbeProductId(event.target.value)}
              placeholder="搜索测试后自动带入"
            />
          </label>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[1180px] text-sm">
            <thead className="bg-slate-50 text-left text-xs text-slate-500 dark:bg-slate-950/35 dark:text-slate-300">
              <tr>
                {[
                  "名称 / 类型",
                  "Base URL",
                  "认证",
                  "Timeout",
                  "健康",
                  "Enabled / Active",
                  "版本",
                  "工具",
                  "操作",
                ].map((label) => (
                  <th className="px-4 py-3 font-semibold" key={label}>
                    {label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {items.map((source) => (
                <tr
                  className={`cursor-pointer border-t border-slate-100 dark:border-slate-700/80 ${selectedSourceId === source.id ? "bg-emerald-50/60" : ""}`}
                  key={source.id}
                  onClick={() => setSelectedSourceId(source.id)}
                >
                  <td className="px-4 py-4">
                    <p className="font-semibold">{source.name}</p>
                    <p className="mt-1 text-xs text-slate-500">
                      HTTP Product v1
                    </p>
                  </td>
                  <td className="max-w-[240px] truncate px-4 py-4 font-mono text-xs">
                    {source.base_url}
                  </td>
                  <td className="px-4 py-4 text-xs">
                    {source.authentication_type === "none"
                      ? "无"
                      : source.credential_configured
                        ? "受保护引用"
                        : "引用缺失"}
                  </td>
                  <td className="px-4 py-4">{source.timeout_seconds}s</td>
                  <td className="px-4 py-4">
                    <AgentStatusTag
                      value={source.last_test_status || "unknown"}
                    />
                  </td>
                  <td className="px-4 py-4 text-xs">
                    {source.enabled ? "已启用" : "停用"} ·{" "}
                    {source.active ? "Active" : "非 Active"}
                  </td>
                  <td className="px-4 py-4">v{source.version}</td>
                  <td className="px-4 py-4">
                    {groups.find(
                      (group) => group.provider_source_id === source.id,
                    )?.tools.length || 0}
                  </td>
                  <td
                    className="px-4 py-4"
                    onClick={(event) => event.stopPropagation()}
                  >
                    <div className="flex flex-wrap gap-2 text-xs font-semibold">
                      <button
                        type="button"
                        className="text-emerald-700 hover:underline"
                        onClick={() => void action("activate", source)}
                      >
                        激活
                      </button>
                      <button type="button" onClick={() => open(source)}>
                        编辑
                      </button>
                      <button
                        type="button"
                        onClick={() => void test(source, "connection")}
                      >
                        <TestTube2 className="mr-1 inline" size={13} />
                        健康测试
                      </button>
                      <button
                        type="button"
                        onClick={() => void action("toggle", source)}
                      >
                        <Power className="mr-1 inline" size={13} />
                        {source.enabled ? "停用" : "启用"}
                      </button>
                      <button
                        type="button"
                        className="text-rose-700 hover:underline"
                        onClick={() => void action("delete", source)}
                      >
                        <Trash2 className="mr-1 inline" size={13} />
                        删除
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
              {items.length === 0 && (
                <tr>
                  <td
                    colSpan={9}
                    className="p-8 text-center text-sm text-slate-500"
                  >
                    暂无数据源。
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </AgentSectionCard>
      {selectedSource && (
        <AgentSectionCard>
          <div className="grid gap-6 xl:grid-cols-[300px_minmax(0,1fr)]">
            <section>
              <h3 className="font-semibold">数据源详情</h3>
              <dl className="mt-4 grid grid-cols-[auto_1fr] gap-x-4 gap-y-3 text-sm">
                <dt className="text-slate-500">基本信息</dt>
                <dd className="font-semibold">{selectedSource.name}</dd>
                <dt className="text-slate-500">认证</dt>
                <dd>
                  {selectedSource.authentication_type === "none"
                    ? "无"
                    : "受保护引用"}
                </dd>
                <dt className="text-slate-500">网络安全</dt>
                <dd>只读 GET · SSRF 防护</dd>
                <dt className="text-slate-500">健康状态</dt>
                <dd>{selectedSource.last_test_status || "未测试"}</dd>
                <dt className="text-slate-500">版本</dt>
                <dd>v{selectedSource.version}</dd>
              </dl>
            </section>
            <section>
              <div className="flex items-center justify-between">
                <h3 className="font-semibold">工具列表</h3>
                <span className="text-xs text-slate-500">
                  {selectedGroup?.tools.length || 0} 个受管理定义
                </span>
              </div>
              <div className="mt-3 divide-y divide-slate-100 border-y border-slate-200">
                {selectedGroup?.tools.map((tool) => (
                  <button
                    type="button"
                    key={tool.id}
                    className="flex w-full items-center justify-between gap-3 px-2 py-3 text-left hover:bg-slate-50"
                    onClick={() => {setSelectedTool(tool);setToolTab('basic')}}
                  >
                    <span>
                      <strong className="block text-sm">
                        {tool.display_name}
                      </strong>
                      <code className="text-xs text-slate-500">
                        {tool.stable_tool_name}
                      </code>
                      <span className="ml-2 text-xs text-slate-500">
                        {tool.read_only ? "只读" : "有副作用"} · {tool.method}
                      </span>
                    </span>
                    <span className="flex items-center gap-2 text-xs">
                      <AgentStatusTag
                        value={tool.enabled ? "enabled" : "disabled"}
                      />
                      <ChevronRight size={15} />
                    </span>
                  </button>
                )) || (
                  <p className="py-5 text-sm text-amber-700">
                    工具组迁移尚未完成。
                  </p>
                )}
              </div>
            </section>
          </div>
        </AgentSectionCard>
      )}
      {result && (
        <AgentSectionCard>
          <h3 className="font-semibold">最近测试结果</h3>
          <p className="mt-2 text-sm">
            {result.success ? "成功" : "失败"} · {result.latency_ms} ms ·{" "}
            {result.result_count} 条 · {result.error_code || "无安全错误码"}
          </p>
          <div className="mt-3">
            <SafeJsonViewer value={result.sample} label="安全测试投影" />
          </div>
        </AgentSectionCard>
      )}
      {selectedTool && (
        <div
          className="fixed inset-0 z-50 flex justify-end bg-slate-950/45"
          role="dialog"
          aria-modal="true"
          aria-label="工具定义详情"
        >
          <aside className="flex h-full w-full max-w-2xl flex-col bg-white shadow-2xl dark:bg-slate-950">
            <header className="flex items-start justify-between border-b border-slate-200 p-5">
              <div>
                <p className="text-xs font-semibold text-emerald-700">
                  工具定义
                </p>
                <h3 className="mt-1 text-lg font-semibold">
                  {selectedTool.display_name}
                </h3>
                <code className="text-xs text-slate-500">
                  {selectedTool.stable_tool_name}
                </code>
              </div>
              <button
                type="button"
                className="rounded p-2 hover:bg-slate-100"
                onClick={() => setSelectedTool(null)}
                aria-label="关闭工具详情"
              >
                <X size={18} />
              </button>
            </header>
            <nav className="sticky top-0 z-10 flex gap-1 overflow-x-auto border-b border-slate-200 bg-white px-4 py-2" aria-label="工具定义标签">{([['basic','基本信息'],['input','输入字段'],['output','输出字段'],['mapping','技术映射'],['test','测试结果']] as const).map(([key,label])=><button type="button" key={key} className={`rounded-md px-3 py-2 text-sm font-semibold ${toolTab===key?'bg-slate-900 text-white':'text-slate-600 hover:bg-slate-100'}`} onClick={()=>setToolTab(key)}>{label}</button>)}</nav>
            <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-5">
              {toolTab==='basic' && <div className="grid gap-4 md:grid-cols-2">
                <label className="text-sm font-medium">
                  用户可读名称
                  <input
                    className={agentFieldClass}
                    value={selectedTool.display_name}
                    onChange={(event) =>
                      setSelectedTool((current) =>
                        current
                          ? { ...current, display_name: event.target.value }
                          : current,
                      )
                    }
                  />
                </label>
                <label className="text-sm font-medium">
                  URL / Path
                  <input
                    className={agentFieldClass}
                    value={selectedTool.path_template}
                    onChange={(event) =>
                      setSelectedTool((current) =>
                        current
                          ? { ...current, path_template: event.target.value }
                          : current,
                      )
                    }
                  />
                </label>
                <label className="text-sm font-medium md:col-span-2">
                  描述
                  <textarea
                    className={`${agentFieldClass} min-h-32 resize-y`}
                    value={selectedTool.description}
                    onChange={(event) =>
                      setSelectedTool((current) =>
                        current
                          ? { ...current, description: event.target.value }
                          : current,
                      )
                    }
                  />
                </label>
                <label className="text-sm font-medium">
                  HTTP Method
                  <input className={agentFieldClass} value="GET" disabled />
                </label>
                <label className="text-sm font-medium">
                  Timeout（秒）
                  <input
                    className={agentFieldClass}
                    type="number"
                    min="1"
                    max="30"
                    value={selectedTool.timeout_seconds}
                    onChange={(event) =>
                      setSelectedTool((current) =>
                        current
                          ? {
                              ...current,
                              timeout_seconds: Number(event.target.value),
                            }
                          : current,
                      )
                    }
                  />
                </label>
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={selectedTool.enabled}
                    onChange={(event) =>
                      setSelectedTool((current) =>
                        current
                          ? { ...current, enabled: event.target.checked }
                          : current,
                      )
                    }
                  />
                  启用工具
                </label>
                <span className="text-sm text-slate-500">
                  只读：是 · 版本 v{selectedTool.version}
                </span>
              </div>}
              {toolTab==='input' && <SchemaFieldTable schema={selectedTool.input_schema_json} modelVisible={selectedTool.model_visible_fields} debugVisible={selectedTool.debug_visible_fields} input />}
              {toolTab==='output' && <SchemaFieldTable schema={selectedTool.output_schema_json} modelVisible={selectedTool.model_visible_fields} debugVisible={selectedTool.debug_visible_fields} />}
              {toolTab==='mapping' && <div className="space-y-4"><SafeJsonViewer value={selectedTool.parameter_mapping_json} label="Request mapping"/><SafeJsonViewer value={selectedTool.response_mapping_json} label="Response mapping"/></div>}
              {toolTab==='test' && (result?<SafeJsonViewer value={result.sample} label="安全测试结果"/>:<p className="text-sm text-slate-500">尚无测试结果。</p>)}
            </div>
            <footer className="flex justify-end gap-2 border-t border-slate-200 p-4">
              <button
                type="button"
                className={agentSecondaryButtonClass}
                onClick={() => setSelectedTool(null)}
              >
                取消
              </button>
              <button
                type="button"
                className={agentPrimaryButtonClass}
                onClick={() => void saveTool()}
              >
                <Save size={16} />
                保存工具定义
              </button>
            </footer>
          </aside>
        </div>
      )}
      {editing && (
        <div
          className="fixed inset-0 z-50 flex justify-end bg-slate-950/45"
          role="dialog"
          aria-modal="true"
        >
          <aside className="flex h-full w-full max-w-2xl flex-col bg-white shadow-2xl dark:bg-slate-950">
            <header className="flex items-start justify-between border-b border-slate-200 p-5 dark:border-slate-800">
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-emerald-700">
                  当前平台用户
                </p>
                <h3 className="mt-1 text-lg font-semibold">
                  {editing === "new" ? "新增数据源" : "编辑数据源"}
                </h3>
              </div>
              <button
                type="button"
                className="rounded-lg p-2 hover:bg-slate-100"
                onClick={() => setEditing(null)}
                aria-label="关闭"
              >
                <X size={18} />
              </button>
            </header>
            <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-5">
              <section>
                <h4 className="font-semibold">1. 基本信息与认证</h4>
                <div className="mt-3 grid gap-4 md:grid-cols-2">
                  <label className="text-sm font-medium">
                    名称
                    <input
                      className={agentFieldClass}
                      value={form.name}
                      onChange={(e) =>
                        setForm((v) => ({ ...v, name: e.target.value }))
                      }
                    />
                  </label>
                  <label className="text-sm font-medium">
                    Base URL
                    <input
                      className={agentFieldClass}
                      value={form.base_url}
                      onChange={(e) =>
                        setForm((v) => ({ ...v, base_url: e.target.value }))
                      }
                      placeholder="https://catalog.example"
                    />
                  </label>
                  <label className="text-sm font-medium">
                    认证
                    <select
                      className={agentFieldClass}
                      value={form.authentication_type}
                      onChange={(e) =>
                        setForm((v) => ({
                          ...v,
                          authentication_type: e.target
                            .value as ProductSourceInput["authentication_type"],
                        }))
                      }
                    >
                      <option value="none">无</option>
                      <option value="bearer_token_reference">
                        Bearer token 引用
                      </option>
                      <option value="api_key_header_reference">
                        API key header 引用
                      </option>
                    </select>
                  </label>
                  {form.authentication_type !== "none" && (
                    <label className="text-sm font-medium">
                      受保护凭据引用
                      <input
                        className={agentFieldClass}
                        value={form.credential_reference || ""}
                        onChange={(e) =>
                          setForm((v) => ({
                            ...v,
                            credential_reference: e.target.value || null,
                          }))
                        }
                        placeholder="部署配置中的引用名称"
                      />
                      <span className="mt-1 block text-xs font-normal text-slate-500">
                        编辑时只显示配置状态，绝不回显 secret。
                      </span>
                    </label>
                  )}
                  <label className="text-sm font-medium">
                    超时（秒）
                    <input
                      className={agentFieldClass}
                      type="number"
                      min="1"
                      max="30"
                      value={form.timeout_seconds}
                      onChange={(e) =>
                        setForm((v) => ({
                          ...v,
                          timeout_seconds: Number(e.target.value),
                        }))
                      }
                    />
                  </label>
                </div>
              </section>
              <section>
                <h4 className="font-semibold">网络安全</h4>
                <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
                  <dt className="text-slate-500">协议</dt>
                  <dd>HTTP(S)，服务端 SSRF 校验</dd>
                  <dt className="text-slate-500">重定向</dt>
                  <dd>禁止跨域跳转</dd>
                  <dt className="text-slate-500">工具方法</dt>
                  <dd>仅服务端批准的只读 GET</dd>
                </dl>
              </section>
              <p className="border-l-4 border-amber-500 bg-amber-50 p-3 text-xs text-amber-950">
                Endpoint、参数映射、响应映射和安全输出 Schema
                请在保存数据源后，进入下方各工具定义独立管理。
              </p>
            </div>
            <footer className="flex justify-end gap-2 border-t border-slate-200 p-4 dark:border-slate-800">
              <button
                type="button"
                className={agentSecondaryButtonClass}
                onClick={() => setEditing(null)}
              >
                取消
              </button>
              <button
                type="button"
                className={agentPrimaryButtonClass}
                onClick={() => void save()}
              >
                <Save size={16} />
                保存
              </button>
            </footer>
          </aside>
        </div>
      )}
    </div>
  );
}
