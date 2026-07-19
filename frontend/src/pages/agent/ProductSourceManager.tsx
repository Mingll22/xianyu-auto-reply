import { useCallback, useEffect, useRef, useState, type ChangeEvent } from "react";
import {
  Activity,
  ChevronDown,
  ChevronRight,
  Database,
  FileJson2,
  ListChecks,
  PanelLeftClose,
  PanelLeftOpen,
  Play,
  Plus,
  Power,
  Save,
  Search,
  Settings2,
  SlidersHorizontal,
  Trash2,
  X,
} from "lucide-react";
import {
  createProductSource,
  debugAgentTool,
  deleteProductSource,
  disableProductSource,
  enableProductSource,
  getAgentToolGroups,
  getProductSources,
  importOpenAPI,
  previewOpenAPI,
  updateAgentToolDefinition,
  updateAgentToolFields,
  updateProductSource,
  type AgentToolDefinition,
  type AgentToolDebugResult,
  type AgentToolFieldMapping,
  type AgentToolGroup,
  type ProductSource,
  type ProductSourceInput,
} from "@/api/agent";
import { getApiErrorMessage } from "@/utils/apiError";
import { useUIStore } from "@/store/uiStore";
import {
  AgentPageHeader,
  AgentStatusTag,
  SafeErrorPanel,
  agentFieldClass,
  agentPrimaryButtonClass,
  agentSecondaryButtonClass,
} from "./AgentPageLayout";
import { SafeJsonViewer } from "./SafeJsonViewer";

type Capability = "categories" | "search" | "detail";
const capabilityMeta: Record<Capability, {title:string;description:string;stableName:string}> = {
  categories: {title:"获取类别",description:"读取分类树，供商品查询导航和 Agent 理解类目范围。",stableName:"product.list_categories"},
  search: {title:"搜索商品",description:"按关键词与分类查询候选商品，返回安全商品摘要。",stableName:"product.search_products"},
  detail: {title:"商品详情",description:"根据已知商品 ID 获取单个商品的安全详情。",stableName:"product.get_product_detail"},
};
const sourceTabs = [
  {key:"overview",label:"数据源介绍",icon:Database},
  {key:"tools",label:"工具列表",icon:ListChecks},
  {key:"settings",label:"设置",icon:SlidersHorizontal},
  {key:"health",label:"健康测试",icon:Activity},
] as const;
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
  example?: unknown;
  title?: string;
  properties?: Record<string, JsonSchemaField>;
  required?: string[];
  items?: JsonSchemaField;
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

type DebugFieldValues = Record<string, string>;

function schemaPrimitiveType(field: JsonSchemaField) {
  if (field.type && field.type !== "null") return field.type;
  return field.anyOf?.map((item) => item.type).find((value) => value && value !== "null") || "string";
}

function schemaAtPath(schema: Record<string, unknown>, path: string): JsonSchemaField {
  let node = schema as JsonSchemaField;
  for (const part of path.split(".").filter(Boolean)) {
    const container = node.type === "array" ? node.items : node;
    node = container?.properties?.[part] || {};
  }
  return node;
}

function schemaNodeHasMappedLeaf(
  node: JsonSchemaField,
  path: string,
  mapping: Record<string, AgentToolFieldMapping>,
): boolean {
  const childNode = node?.type === "array" && node.items?.properties ? node.items : node;
  if (childNode?.properties) {
    return Object.entries(childNode.properties).some(([name, child]) =>
      schemaNodeHasMappedLeaf(child, path ? `${path}.${name}` : name, mapping),
    );
  }
  return mapping[path]?.mapped === true;
}

export function sortMappedSchemaEntries(
  properties: Record<string, JsonSchemaField>,
  mapping: Record<string, AgentToolFieldMapping>,
  prefix = "",
): Array<[string, JsonSchemaField]> {
  return Object.entries(properties)
    .map((entry, index) => ({
      entry,
      index,
      mapped: schemaNodeHasMappedLeaf(
        entry[1],
        prefix ? `${prefix}.${entry[0]}` : entry[0],
        mapping,
      ),
    }))
    .sort((left, right) => Number(right.mapped) - Number(left.mapped) || left.index - right.index)
    .map(({ entry }) => entry);
}

export function getToolDebugSchema(tool: AgentToolDefinition): Record<string, unknown> {
  if (tool.debug_input_schema_json && Object.keys(tool.debug_input_schema_json).length) {
    return tool.debug_input_schema_json;
  }
  if (tool.tool_kind !== "openapi_http_get_v1") return tool.input_schema_json;
  const source = tool.input_schema_json || {};
  const sourceRequired = new Set(Array.isArray(source.required) ? source.required.map(String) : []);
  const properties: Record<string, JsonSchemaField> = {};
  const required: string[] = [];
  Object.entries(tool.field_mapping_json.input || {}).forEach(([sourcePath, config]) => {
    if (config.mapped !== true || config.mappable === false) return;
    const internalName = config.internal_name?.trim();
    if (!internalName || properties[internalName]) return;
    properties[internalName] = schemaAtPath(source, sourcePath);
    if (sourceRequired.has(sourcePath)) required.push(internalName);
  });
  return { type: "object", properties, ...(required.length ? { required } : {}) };
}

function debugExample(field: JsonSchemaField) {
  return field.example ?? field.examples?.[0] ?? field.default;
}

export function createToolDebugValues(schema: Record<string, unknown>): DebugFieldValues {
  const properties = (schema.properties || {}) as Record<string, JsonSchemaField>;
  return Object.fromEntries(Object.entries(properties).map(([name, field]) => {
    const value = debugExample(field);
    if (value == null) return [name, ""];
    return [name, typeof value === "object" ? JSON.stringify(value) : String(value)];
  }));
}

export function buildToolDebugArguments(schema: Record<string, unknown>, values: DebugFieldValues) {
  const properties = (schema.properties || {}) as Record<string, JsonSchemaField>;
  const required = new Set(Array.isArray(schema.required) ? schema.required.map(String) : []);
  const argumentsJson: Record<string, unknown> = {};
  const errors: Record<string, string> = {};
  Object.entries(properties).forEach(([name, field]) => {
    const raw = values[name]?.trim() || "";
    if (!raw) {
      if (required.has(name)) errors[name] = "此字段为必填项";
      return;
    }
    const type = schemaPrimitiveType(field);
    try {
      if (type === "integer") {
        const value = Number(raw);
        if (!Number.isInteger(value)) throw new Error("请输入整数");
        argumentsJson[name] = value;
      } else if (type === "number") {
        const value = Number(raw);
        if (!Number.isFinite(value)) throw new Error("请输入数字");
        argumentsJson[name] = value;
      } else if (type === "boolean") {
        if (raw !== "true" && raw !== "false") throw new Error("请选择 true 或 false");
        argumentsJson[name] = raw === "true";
      } else if (type === "object" || type === "array") {
        const value = JSON.parse(raw) as unknown;
        if (type === "array" ? !Array.isArray(value) : !value || Array.isArray(value) || typeof value !== "object") throw new Error(type === "array" ? "请输入 JSON 数组" : "请输入 JSON 对象");
        argumentsJson[name] = value;
      } else {
        argumentsJson[name] = raw;
      }
    } catch (cause) {
      errors[name] = cause instanceof Error ? cause.message : "字段格式无效";
    }
  });
  return { argumentsJson, errors };
}

function SchemaFieldTable({schema,modelVisible,debugVisible,input=false}:{schema:Record<string,unknown>;modelVisible:string[];debugVisible:string[];input?:boolean}) {
  const properties = (schema.properties || {}) as Record<string, JsonSchemaField>;
  const required = new Set(Array.isArray(schema.required) ? schema.required.map(String) : []);
  const rows = Object.entries(properties);
  if (!rows.length) return <p className="text-sm text-slate-500">此工具没有{input?"输入":"输出"}字段。</p>;
  return <div className="overflow-hidden rounded-xl border border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-900">
    <div className="hidden min-h-10 grid-cols-[minmax(180px,.8fr)_minmax(260px,1.6fr)_minmax(180px,.7fr)] items-center gap-4 border-b border-slate-200 bg-slate-50 px-4 text-xs font-semibold text-slate-600 md:grid dark:border-slate-700 dark:bg-slate-800"><span>字段</span><span>字段含义</span><span>可见范围</span></div>
    <div className="divide-y divide-slate-100 dark:divide-slate-800">{rows.map(([name,field])=><div key={name} className="grid gap-3 bg-white px-4 py-3 md:grid-cols-[minmax(180px,.8fr)_minmax(260px,1.6fr)_minmax(180px,.7fr)] md:items-center md:gap-4 dark:bg-slate-900">
      <div className="min-w-0"><span className="relative inline-flex max-w-full pr-2 font-mono text-sm font-semibold text-slate-950 dark:text-white">{name}{required.has(name)&&<sup className="absolute -right-0.5 -top-1 text-sm font-bold text-rose-600" aria-label="必填">*</sup>}</span><p className="mt-1 text-xs text-slate-500">{schemaType(field)}{schemaRange(field)!=="—"?` · ${schemaRange(field)}`:""}</p></div>
      <p className="text-sm leading-5 text-slate-700 dark:text-slate-300">{field.description||"暂无描述"}</p>
      <div className="flex flex-wrap gap-1.5 text-xs"><span className={`rounded-full px-2 py-1 font-semibold ${input||modelVisible.includes(name)?"bg-emerald-50 text-emerald-800":"bg-slate-100 text-slate-500"}`}>模型{input||modelVisible.includes(name)?"可见":"不可见"}</span><span className={`rounded-full px-2 py-1 font-semibold ${input||debugVisible.includes(name)?"bg-sky-50 text-sky-800":"bg-slate-100 text-slate-500"}`}>调试{input||debugVisible.includes(name)?"可见":"不可见"}</span></div>
    </div>)}</div>
  </div>;
}

function ToolDebugForm({ schema, values, errors, onChange }: { schema: Record<string, unknown>; values: DebugFieldValues; errors: Record<string, string>; onChange: (name: string, value: string) => void }) {
  const properties = (schema.properties || {}) as Record<string, JsonSchemaField>;
  const required = new Set(Array.isArray(schema.required) ? schema.required.map(String) : []);
  const rows = Object.entries(properties);
  if (!rows.length) return <p className="rounded-xl border border-dashed border-slate-300 px-4 py-5 text-sm text-slate-500">此工具不需要输入参数，可直接运行。</p>;
  const control = (name: string, field: JsonSchemaField) => {
    const type = schemaPrimitiveType(field);
    const common = {
      id: `agent-tool-debug-${name.replace(/[^A-Za-z0-9_-]/g, "-")}`,
      name: `tool_debug_${name.replace(/[^A-Za-z0-9_]/g, "_")}`,
      value: values[name] || "",
      "aria-label": `${name} 的值`,
      "aria-invalid": errors[name] ? true : undefined,
      "aria-required": required.has(name),
      onChange: (event: ChangeEvent<HTMLInputElement | HTMLSelectElement>) => onChange(name, event.target.value),
      className: `h-9 w-full min-w-0 rounded-lg border bg-white px-2.5 text-sm text-slate-900 outline-none transition focus:ring-2 ${errors[name] ? "border-rose-400 focus:border-rose-500 focus:ring-rose-500/15" : "border-slate-300 focus:border-emerald-500 focus:ring-emerald-500/15"}`,
    };
    if (field.enum?.length) return <select {...common}><option value="">请选择</option>{field.enum.map((value) => <option key={String(value)} value={String(value)}>{String(value)}</option>)}</select>;
    if (type === "boolean") return <select {...common}><option value="">请选择</option><option value="true">true</option><option value="false">false</option></select>;
    return <input {...common} type={type === "integer" || type === "number" ? "number" : "text"} step={type === "integer" ? "1" : type === "number" ? "any" : undefined} placeholder={type === "object" ? "输入 JSON 对象" : type === "array" ? "输入 JSON 数组" : required.has(name) ? "必填" : "可选"} />;
  };
  return <div className="overflow-hidden rounded-xl border border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-900">
    <div className="hidden min-h-10 grid-cols-[minmax(130px,.65fr)_minmax(180px,1fr)_90px_minmax(130px,.7fr)_minmax(220px,1.25fr)] items-center gap-3 border-b border-slate-200 bg-slate-100 px-4 text-xs font-semibold text-slate-600 md:grid dark:border-slate-700 dark:bg-slate-800"><span>字段名</span><span>值</span><span>类型</span><span>示例</span><span>描述</span></div>
    <div className="divide-y divide-slate-100 dark:divide-slate-800">{rows.map(([name, field]) => {
      const example = debugExample(field);
      return <div key={name} className="grid gap-2 bg-white px-4 py-3 md:grid-cols-[minmax(130px,.65fr)_minmax(180px,1fr)_90px_minmax(130px,.7fr)_minmax(220px,1.25fr)] md:items-start md:gap-3 dark:bg-slate-900">
        <label htmlFor={`agent-tool-debug-${name.replace(/[^A-Za-z0-9_-]/g, "-")}`} className="relative inline-flex w-fit max-w-full pr-2 pt-2 font-mono text-sm font-semibold text-slate-950 dark:text-white">{name}{required.has(name)&&<sup className="absolute -right-0.5 top-0.5 text-sm font-bold text-rose-600" aria-label="必填">*</sup>}</label>
        <div>{control(name, field)}{errors[name]&&<p className="mt-1 text-xs font-medium text-rose-700" role="alert">{errors[name]}</p>}</div>
        <span className="pt-2 font-mono text-xs text-slate-600 dark:text-slate-300">{schemaType(field)}</span>
        <code className="break-all pt-2 text-xs text-slate-500">{example == null ? "—" : typeof example === "string" ? example : JSON.stringify(example)}</code>
        <p className="pt-1.5 text-xs leading-5 text-slate-600 dark:text-slate-300">{field.description || "暂无描述"}</p>
      </div>;
    })}</div>
  </div>;
}

export function MappedSchemaTree({schema, mapping, onSchemaChange, onMappingChange, direction, defaultMapped=false}:{schema:Record<string,any>;mapping:Record<string,AgentToolFieldMapping>;onSchemaChange:(schema:Record<string,any>)=>void;onMappingChange:(mapping:Record<string,AgentToolFieldMapping>)=>void;direction:"input"|"output";defaultMapped?:boolean}) {
  const cloneSchema = <T,>(value:T):T => JSON.parse(JSON.stringify(value)) as T;
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const updateDescription = (path:string, description:string) => {
    const next = cloneSchema(schema);
    let node:any = next;
    for (const part of path.split(".")) {
      const container = node?.type === "array" ? node.items : node;
      node = container?.properties?.[part];
    }
    if (node) node.description = description;
    onSchemaChange(next);
    const current = mapping[path] || { internal_name:path.split(".").at(-1) || path, mapped:defaultMapped };
    onMappingChange({...mapping, [path]: {...current, description}});
  };
  const constraintText = (field:JsonSchemaField) => schemaRange(field) === "—" ? "—" : schemaRange(field);
  const rows = (node:JsonSchemaField, prefix:string, depth=0):React.ReactNode[] => {
    const properties = node.properties;
    if (!properties) return [];
    const required = new Set((node.required || []).map(String));
    return sortMappedSchemaEntries(properties, mapping, prefix).flatMap(([name, child]) => {
      const path = prefix ? `${prefix}.${name}` : name;
      const childNode = child?.type === "array" && child.items?.properties ? child.items : child;
      const isBranch = Boolean(childNode?.properties);
      if (isBranch) {
        const branchCollapsed = collapsed.has(path);
        return [
          <button key={`${path}:branch`} type="button" className="grid w-full gap-2 border-b border-emerald-100 bg-emerald-50/75 px-4 py-3 text-left text-sm transition hover:bg-emerald-100/80 md:grid-cols-[minmax(180px,.8fr)_minmax(220px,1.2fr)_minmax(280px,1fr)] md:items-center md:gap-4 dark:border-emerald-900/60 dark:bg-emerald-950/25 dark:hover:bg-emerald-950/40" onClick={()=>setCollapsed(current=>{const next=new Set(current);branchCollapsed?next.delete(path):next.add(path);return next;})}>
            <span className="flex min-w-0 items-start gap-2 text-emerald-950 dark:text-emerald-100" style={{paddingLeft:`${Math.min(depth,2)*16}px`}}>{branchCollapsed?<ChevronRight className="mt-0.5 shrink-0" size={15}/>:<ChevronDown className="mt-0.5 shrink-0" size={15}/>}<span className="min-w-0"><strong className="relative block w-fit max-w-full pr-2 font-mono"><span className="block truncate">{name}</span>{required.has(name)&&<sup className="absolute -right-0.5 -top-1 text-sm font-bold text-rose-600" aria-label="必填">*</sup>}</strong><span className="mt-0.5 block text-xs text-emerald-800/75 dark:text-emerald-200/70">{schemaType(child)}</span></span></span>
            <span className="text-xs leading-5 text-emerald-900/75 dark:text-emerald-100/75">{child.description || `${Object.keys(childNode.properties || {}).length} 个子字段`}</span>
            <span className="justify-self-start rounded-full border border-emerald-200 bg-white/75 px-2.5 py-1 text-xs font-semibold text-emerald-800 md:justify-self-end dark:border-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-200">{branchCollapsed?"展开结构":"收起结构"}</span>
          </button>,
          ...(branchCollapsed ? [] : rows(childNode, path, depth + 1)),
        ];
      }
      const entry = mapping[path] || { internal_name:name, mapped:defaultMapped, mappable:true };
      return [<div key={path} role="row" className="grid gap-3 border-b border-slate-100 bg-white px-4 py-3 text-sm transition hover:bg-slate-50/80 md:grid-cols-[minmax(180px,.8fr)_minmax(220px,1.2fr)_minmax(280px,1fr)] md:items-center md:gap-4 dark:border-slate-800 dark:bg-slate-900 dark:hover:bg-slate-800/60">
        <div className="min-w-0" style={{paddingLeft:`${Math.min(depth,2)*16}px`}}><span className="relative inline-flex max-w-full pr-2 font-mono font-semibold text-slate-950 dark:text-white" title={path}>{name}{required.has(name)&&<sup className="absolute -right-0.5 -top-1 text-sm font-bold text-rose-600" aria-label="必填">*</sup>}</span><p className="mt-1 truncate text-xs text-slate-500">{schemaType(child)}{constraintText(child)!=="—"?` · ${constraintText(child)}`:""}</p></div>
        <input name={`field_description_${path.replace(/[^A-Za-z0-9_]/g, "_")}`} aria-label={`${path} 字段描述`} className="min-w-0 rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-xs outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/15" value={child.description || entry.description || ""} placeholder="补充这个字段的业务含义" onChange={e=>updateDescription(path,e.target.value)} />
        <div className="grid min-w-0 grid-cols-[18px_42px_minmax(0,1fr)] items-center gap-2"><span aria-label={`${direction === "input" ? "输入" : "输出"}数据流向`} className="text-center font-semibold text-slate-400">{direction === "input" ? "←" : "→"}</span><label className="relative inline-flex h-6 w-10 items-center"><input name={`field_mapped_${path.replace(/[^A-Za-z0-9_]/g, "_")}`} aria-label={`${path} 是否映射`} type="checkbox" className="peer sr-only" disabled={entry.mappable === false} checked={entry.mapped === true} onChange={e=>onMappingChange({...mapping,[path]:{...entry,mapped:e.target.checked}})} /><span className="absolute inset-0 rounded-full bg-slate-200 transition peer-checked:bg-emerald-600 peer-disabled:cursor-not-allowed peer-disabled:opacity-50 peer-focus-visible:ring-2 peer-focus-visible:ring-emerald-500 peer-focus-visible:ring-offset-2"/><span className="absolute left-1 h-4 w-4 rounded-full bg-white shadow-sm transition peer-checked:translate-x-4"/></label><input name={`field_mapping_${path.replace(/[^A-Za-z0-9_]/g, "_")}`} aria-label={`${path} 平台工具字段`} className="min-w-0 rounded-lg border border-slate-300 bg-white px-2.5 py-2 font-mono text-xs font-semibold text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/15 disabled:bg-slate-100 disabled:text-slate-400" disabled={entry.mappable === false || entry.mapped !== true} value={entry.internal_name || name} onChange={e=>onMappingChange({...mapping,[path]:{...entry,internal_name:e.target.value}})} /></div>
      </div>];
    });
  };
  return <div className="overflow-hidden rounded-xl border border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-900"><div role="row" className="sticky top-0 z-[1] hidden min-h-10 grid-cols-[minmax(180px,.8fr)_minmax(220px,1.2fr)_minmax(280px,1fr)] items-center gap-4 border-b border-slate-200 bg-slate-100 px-4 text-xs font-semibold text-slate-600 md:grid dark:border-slate-700 dark:bg-slate-800"><span className="flex items-center gap-2">接口原始字段<span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-semibold text-emerald-800 dark:bg-emerald-900/50 dark:text-emerald-200">已启用优先</span></span><span>字段含义</span><span>平台工具字段</span></div>{rows(schema as JsonSchemaField,"")}</div>;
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
type ToolDefinitionTab = "basic" | "input" | "output" | "debug";

export function ToolDefinitionToolbar({toolTab,saving,onTabChange,onCancel,onSave}:{toolTab:ToolDefinitionTab;saving:boolean;onTabChange:(tab:ToolDefinitionTab)=>void;onCancel:()=>void;onSave:()=>void}) {
  return <nav className="sticky top-0 z-10 flex items-center gap-3 border-b border-slate-200 bg-white px-4 py-2" aria-label="工具定义标签">
    <div className="flex min-w-0 flex-1 gap-1 overflow-x-auto">{([['basic','基本信息'],['input','输入字段'],['output','输出字段'],['debug','工具调试']] as const).map(([key,label])=><button type="button" key={key} className={`shrink-0 rounded-md px-3 py-2 text-sm font-semibold ${toolTab===key?'bg-slate-900 text-white':'text-slate-600 hover:bg-slate-100'}`} onClick={()=>onTabChange(key)}>{label}</button>)}</div>
    <div className="ml-auto flex shrink-0 items-center gap-2">
      <button type="button" className={agentSecondaryButtonClass} disabled={saving} onClick={onCancel}>取消</button>
      <button type="button" className={agentPrimaryButtonClass} disabled={saving} onClick={onSave}><Save size={16}/>{saving ? "保存中…" : "保存工具定义"}</button>
    </div>
  </nav>;
}

const blank = (): ProductSourceInput => ({
  name: "真实库存商品库",
  source_type: "http_product_v1",
  base_url: "http://inventory-reverse:18080",
  enabled: false,
  categories_endpoint: "/api/categories/tree",
  search_endpoint: "/api/products",
  detail_endpoint: "/api/products/{product_id}",
  parameter_mapping_json: clone(defaultParameters),
  response_mapping_json: clone(defaultResponseMapping),
  protected_price_mapping_json: { preprice: "preprice" },
  authentication_type: "none",
  credential_reference: null,
  timeout_seconds: 8,
});

export function ProductSourceManager() {
  const addToast = useUIStore((state) => state.addToast);
  const [items, setItems] = useState<ProductSource[]>([]);
  const [groups, setGroups] = useState<AgentToolGroup[]>([]);
  const [selectedSourceId, setSelectedSourceId] = useState<number | null>(null);
  const [sourceTab, setSourceTab] = useState<"overview" | "tools" | "settings" | "health">("overview");
  const [selectedTool, setSelectedTool] = useState<AgentToolDefinition | null>(
    null,
  );
  const [toolTab,setToolTab]=useState<ToolDefinitionTab>('basic');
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
  >({ preprice: "preprice" });
  const [error, setError] = useState<string | null>(null);
  const [toolDebugResult, setToolDebugResult] = useState<AgentToolDebugResult | null>(null);
  const [debugFieldValues, setDebugFieldValues] = useState<DebugFieldValues>({});
  const [debugFieldErrors, setDebugFieldErrors] = useState<Record<string, string>>({});
  const [debugBusy, setDebugBusy] = useState(false);
  const [toolSaving, setToolSaving] = useState(false);
  const [openApiImportOpen, setOpenApiImportOpen] = useState(false);
  const [openApiText, setOpenApiText] = useState("");
  const [openApiName, setOpenApiName] = useState("OpenAPI 商品源");
  const [openApiBaseUrl, setOpenApiBaseUrl] = useState("http://inventory-reverse:18080");
  const [openApiMode, setOpenApiMode] = useState<"new"|"append">("new");
  const [openApiSourceId, setOpenApiSourceId] = useState<number | null>(null);
  const [openApiOperations, setOpenApiOperations] = useState<Array<{operation_id:string;display_name:string;description:string;path_template:string}>>([]);
  const [openApiAssignments, setOpenApiAssignments] = useState<Record<Capability,string>>({categories:"",search:"",detail:""});
  const [openApiSelectedOperationIds, setOpenApiSelectedOperationIds] = useState<string[]>([]);
  const [openApiError, setOpenApiError] = useState<string | null>(null);
  const [sourceQuery, setSourceQuery] = useState("");
  const [toolQuery, setToolQuery] = useState("");
  const [sourceListCollapsed, setSourceListCollapsed] = useState(() =>
    typeof window !== "undefined" && window.localStorage.getItem("agent-product-source-list-collapsed") === "1",
  );
  const [sourceAction, setSourceAction] = useState<{ id: number; kind: "toggle" | "delete" } | null>(null);
  const openApiFileRef = useRef<HTMLInputElement | null>(null);
  const load = useCallback(async () => {
    try {
      const [nextItems, nextGroups] = await Promise.all([
        getProductSources(),
        getAgentToolGroups(),
      ]);
      if (!Array.isArray(nextItems) || !Array.isArray(nextGroups)) {
        throw new Error("商品数据源接口返回格式无效");
      }
      setItems(nextItems);
      setGroups(nextGroups);
      setSelectedSourceId(
        (current) =>
          (current && nextItems.some((item) => item.id === current) ? current : nextItems[0]?.id) || null,
      );
      setError(null);
    } catch (cause) {
      setError(getApiErrorMessage(cause, "无法读取商品数据源"));
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => {
    window.localStorage.setItem("agent-product-source-list-collapsed", sourceListCollapsed ? "1" : "0");
  }, [sourceListCollapsed]);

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
      addToast({ type: "success", message: "数据源已保存；默认不会自动启用或激活。" });
      await load();
    } catch (cause) {
      setError(
        getApiErrorMessage(cause, "保存失败；请检查 Endpoint 与受限字段映射。"),
      );
    }
  };
  const action = async (
    kind: "toggle" | "delete",
    source: ProductSource,
  ) => {
    if (sourceAction) return;
    if (kind === "delete" && !window.confirm("删除该数据源？此操作不会影响其他数据源。")) return;
    setSourceAction({ id: source.id, kind });
    setError(null);
    try {
      if (kind === "toggle")
        source.enabled
          ? await disableProductSource(source.id)
          : await enableProductSource(source.id);
      else {
        await deleteProductSource(source.id);
      }
      await load();
      addToast({ type: "success", message: kind === "delete" ? "数据源已删除。" : source.enabled ? "数据源已停用，Agent 将不再访问其中的数据。" : "数据源已启动，Agent 现在可以访问其中的数据。" });
    } catch (cause) {
      setError(getApiErrorMessage(cause, "操作未完成"));
    } finally {
      setSourceAction(null);
    }
  };
  const selectedSource =
    items.find((item) => item.id === selectedSourceId) || null;
  const selectedGroup =
    groups.find((group) => group.provider_source_id === selectedSourceId) ||
    null;
  const saveTool = async () => {
    if (!selectedTool || !selectedGroup) return;
    setToolSaving(true);
    try {
      let refreshed: AgentToolDefinition;
      if (selectedTool.imported_from === "openapi") {
        refreshed = await updateAgentToolFields(selectedGroup.id, selectedTool.id, {
          input_schema_json: selectedTool.input_schema_json,
          output_schema_json: selectedTool.output_schema_json,
          field_mapping_json: selectedTool.field_mapping_json,
        });
        addToast({ type: "success", message: "OpenAPI 工具受限映射已保存。" });
      } else {
        refreshed = await updateAgentToolDefinition(selectedGroup.id, selectedTool.id, {
          display_name: selectedTool.display_name,
          description: selectedTool.description,
          read_only: true,
          method: "GET",
          path_template: selectedTool.path_template,
          parameter_mapping_json: selectedTool.parameter_mapping_json,
          response_mapping_json: selectedTool.response_mapping_json,
          timeout_seconds: selectedTool.timeout_seconds,
          enabled: selectedTool.enabled,
        });
        addToast({ type: "success", message: "工具定义已保存，数据源与 Runtime 已自动刷新。" });
      }
      setSelectedTool(refreshed);
      setToolDebugResult(null);
      setDebugFieldErrors({});
      setDebugFieldValues(createToolDebugValues(getToolDebugSchema(refreshed)));
      await load();
    } catch (cause) {
      setError(getApiErrorMessage(cause, "工具定义保存失败"));
    } finally {
      setToolSaving(false);
    }
  };
  const openTool = (tool: AgentToolDefinition) => {
    setSelectedTool(tool);
    setToolTab("basic");
    setToolDebugResult(null);
    setDebugFieldErrors({});
    setDebugFieldValues(createToolDebugValues(getToolDebugSchema(tool)));
  };
  const openToolDebug = (tool: AgentToolDefinition) => {
    openTool(tool);
    setToolTab("debug");
  };
  const runToolDebug = async () => {
    if (!selectedTool || !selectedGroup) return;
    const schema = getToolDebugSchema(selectedTool);
    const { argumentsJson, errors } = buildToolDebugArguments(schema, debugFieldValues);
    setDebugFieldErrors(errors);
    if (Object.keys(errors).length) {
      addToast({ type: "warning", message: "工具调试参数尚未填写完整。" });
      return;
    }
    setDebugBusy(true);
    try {
      const next = await debugAgentTool(selectedGroup.id, selectedTool.id, argumentsJson);
      setToolDebugResult(next);
      addToast({ type: next.success ? "success" : "error", message: next.success ? "工具调试成功，已返回受限映射结果。" : `工具调试失败：${next.error_code || "source_unavailable"}`, duration: next.success ? 5000 : 6000 });
      await load();
    } catch (cause) {
      const message = getApiErrorMessage(cause, "工具调试失败");
      addToast({ type: "error", message, duration: 6000 });
    } finally {
      setDebugBusy(false);
    }
  };
  const previewOpenApiDocument = async (text: string) => {
    setOpenApiText(text); setOpenApiError(null);
    try {
      const document = JSON.parse(text) as Record<string, unknown>;
      const result = await previewOpenAPI(document);
      const operations = result.operations.map(({operation_id,display_name,description,path_template}) => ({operation_id,display_name,description,path_template}));
      const findOperation = (predicate:(path:string)=>boolean) => operations.find(item=>predicate(item.path_template))?.operation_id || "";
      const assignments = {
        categories:findOperation(path=>/\/categories\/tree\/?$/.test(path)),
        search:findOperation(path=>/\/products\/?$/.test(path)),
        detail:findOperation(path=>/\/products\/\{product_id\}\/?$/.test(path)),
      };
      setOpenApiOperations(operations);
      setOpenApiAssignments(assignments);
      setOpenApiSelectedOperationIds([...new Set(Object.values(assignments).filter(Boolean))]);
      addToast({ type: "success", message: `已读取 ${operations.length} 个 GET 接口。` });
    } catch (cause) { setOpenApiError(getApiErrorMessage(cause, "OpenAPI 解析失败；仅支持 GET 接口")); setOpenApiOperations([]); setOpenApiSelectedOperationIds([]); }
  };
  const submitOpenApiImport = async () => {
    try {
      const document = JSON.parse(openApiText) as Record<string, unknown>;
      const targetSource = items.find(item=>item.id===openApiSourceId);
      await importOpenAPI({name:openApiMode==="append"?(targetSource?.name||openApiName):openApiName,base_url:openApiMode==="append"?(targetSource?.base_url||openApiBaseUrl):openApiBaseUrl,mode:openApiMode,source_id:openApiMode === "append" ? openApiSourceId : null,selected_operation_ids:openApiSelectedOperationIds,capability_operation_ids:openApiAssignments,document});
      setOpenApiImportOpen(false); addToast({ type: "success", message: `已导入 ${openApiSelectedOperationIds.length} 个工具。` }); await load();
    } catch (cause) { setOpenApiError(getApiErrorMessage(cause, "OpenAPI 导入失败")); }
  };
  const parseSelectedOpenApi = async () => {
    const file = openApiFileRef.current?.files?.[0];
    if (file) {
      await previewOpenApiDocument(await file.text());
      return;
    }
    await previewOpenApiDocument(openApiText);
  };

  const visibleSources = items.filter((source) =>
    `${source.name} ${source.base_url}`.toLocaleLowerCase().includes(sourceQuery.trim().toLocaleLowerCase()),
  );
  const selectedTools = selectedGroup?.tools || [];
  const visibleTools = selectedTools.filter((tool) =>
    `${tool.display_name} ${tool.stable_tool_name} ${tool.path_template}`.toLocaleLowerCase().includes(toolQuery.trim().toLocaleLowerCase()),
  );
  const openImport = () => {
    const source = selectedSource;
    setOpenApiMode(source ? "append" : "new");
    setOpenApiSourceId(source?.id || null);
    setOpenApiName(source?.name || "OpenAPI 商品源");
    setOpenApiBaseUrl(source?.base_url || "http://inventory-reverse:18080");
    setOpenApiImportOpen(true);
    setOpenApiError(null);
  };

  return (
    <div className="flex h-full min-h-0 flex-col gap-4">
      <AgentPageHeader
        title="商品数据源"
        actions={<>
          <button type="button" className={agentSecondaryButtonClass} onClick={() => open()}><Plus size={16}/>新增数据源</button>
          <button type="button" className={agentPrimaryButtonClass} onClick={openImport}><FileJson2 size={16}/>导入 OpenAPI</button>
        </>}
      />
      {error && <SafeErrorPanel title="商品数据源操作未完成" detail={error} code="product_source_request_failed"/>}
      <div className={`grid min-h-0 flex-1 gap-3 ${sourceListCollapsed ? "grid-cols-1 grid-rows-1" : "grid-rows-[220px_minmax(0,1fr)] md:grid-cols-[288px_minmax(0,1fr)] md:grid-rows-1"}`} data-testid="product-source-workspace">
        {!sourceListCollapsed &&
        <aside className="agent-panel flex min-h-0 flex-col rounded-[9px] border border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-900" data-testid="product-source-list-panel">
          <div className="flex shrink-0 items-center gap-2 border-b border-slate-100 p-3 dark:border-slate-800">
            <label className="relative min-w-0 flex-1">
              <Search className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" size={15}/>
              <input name="product_source_search" aria-label="搜索数据源" className="h-9 w-full rounded-lg border border-slate-200 bg-white pl-9 pr-3 text-sm outline-none transition focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/15 dark:border-slate-700 dark:bg-slate-900" placeholder="搜索数据源" value={sourceQuery} onChange={(event)=>setSourceQuery(event.target.value)}/>
            </label>
            <span className="ml-auto shrink-0 rounded-full bg-slate-100 px-2 py-1 text-xs font-semibold tabular-nums text-slate-600 dark:bg-slate-800 dark:text-slate-300">{items.length} 个</span>
            <button type="button" className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-500 shadow-sm transition hover:border-emerald-300 hover:text-emerald-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 dark:border-slate-700 dark:bg-slate-900" onClick={()=>setSourceListCollapsed(true)} aria-label="收起数据源列表" aria-expanded="true" title="收起数据源列表"><PanelLeftClose size={16}/></button>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto p-2">
            {visibleSources.map(source=>{const group=groups.find(item=>item.provider_source_id===source.id);const selected=source.id===selectedSourceId;return <button type="button" key={source.id} onClick={()=>{setSelectedSourceId(source.id);setSourceTab("overview");setToolQuery("");}} className={`mb-1.5 w-full rounded-lg border px-3 py-3 text-left transition ${selected?"border-emerald-300 bg-emerald-50 shadow-sm dark:border-emerald-800 dark:bg-emerald-950/30":"border-transparent hover:border-slate-200 hover:bg-slate-50 dark:hover:border-slate-700 dark:hover:bg-slate-800"}`}>
              <span className="flex min-w-0 items-center gap-2"><span className={`h-2 w-2 shrink-0 rounded-full ${source.enabled?"bg-emerald-500":"bg-slate-300"}`}/><strong className="min-w-0 flex-1 truncate text-[15px] font-semibold tracking-tight text-slate-950 dark:text-white">{source.name}</strong></span>
              <span className="mt-2 flex items-center justify-between gap-3 text-[11px] text-slate-500"><span className="tabular-nums">版本 v{source.version}</span><span className="font-semibold tabular-nums text-slate-700 dark:text-slate-300">{group?.tools.length||0} 个工具</span></span>
            </button>})}
            {!visibleSources.length&&<div className="px-4 py-10 text-center"><Database className="mx-auto text-slate-300" size={26}/><p className="mt-2 text-sm font-medium text-slate-600">{items.length?"没有匹配的数据源":"还没有数据源"}</p></div>}
          </div>
        </aside>}
        <section className="agent-panel relative flex min-h-0 flex-col rounded-[9px] border border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-900" data-testid="product-source-detail-panel">
          {selectedSource ? <>
            <header className="shrink-0 border-b border-emerald-100 bg-[linear-gradient(110deg,#ecfdf5_0%,#f8fafc_58%,#ffffff_100%)] px-5 pt-4 dark:border-slate-700 dark:bg-none dark:bg-slate-900">
              <div className="flex min-w-0 flex-wrap items-center justify-between gap-3">
                <div className="flex min-w-0 items-center gap-3">{sourceListCollapsed&&<button type="button" className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-emerald-200 bg-white/85 text-emerald-700 shadow-sm transition hover:border-emerald-400 hover:bg-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 dark:border-slate-700 dark:bg-slate-900" onClick={()=>setSourceListCollapsed(false)} aria-label="展开数据源列表" aria-expanded="false" title="展开数据源列表"><PanelLeftOpen size={17}/></button>}<span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-emerald-700 text-white shadow-sm"><Database size={18}/></span><div className="min-w-0"><h3 className="truncate text-lg font-semibold tracking-tight text-slate-950 dark:text-white">{selectedSource.name}</h3><p className="mt-0.5 text-xs text-slate-500">只读商品能力 · 版本 v{selectedSource.version}</p></div></div>
                <div className="flex shrink-0 items-center gap-2"><AgentStatusTag value={selectedSource.enabled?"enabled":"disabled"}/><button type="button" disabled={sourceAction !== null} className={`inline-flex h-9 items-center gap-2 rounded-lg border px-3 text-sm font-semibold transition disabled:cursor-wait disabled:opacity-55 ${selectedSource.enabled?"border-rose-200 bg-white text-rose-700 hover:bg-rose-50":"border-emerald-700 bg-emerald-700 text-white hover:bg-emerald-800"}`} onClick={()=>void action("toggle",selectedSource)}><Power size={15}/>{sourceAction?.id===selectedSource.id&&sourceAction.kind==="toggle"?(selectedSource.enabled?"正在停用…":"正在启动…"):(selectedSource.enabled?"停用":"启动")}</button></div>
              </div>
              <nav className="mt-4 flex gap-1 overflow-x-auto rounded-t-xl bg-white/70 p-1 ring-1 ring-inset ring-emerald-100/80 dark:bg-slate-950/30 dark:ring-slate-700" role="tablist" aria-label="数据源详情标签">{sourceTabs.map(({key,label,icon:Icon})=><button type="button" key={key} role="tab" aria-selected={sourceTab===key} className={`inline-flex shrink-0 items-center gap-2 rounded-lg px-3.5 py-2 text-sm font-semibold transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 ${sourceTab===key?"bg-emerald-700 text-white shadow-sm":"text-slate-600 hover:bg-emerald-50 hover:text-emerald-800 dark:text-slate-300 dark:hover:bg-slate-800"}`} onClick={()=>setSourceTab(key)}><Icon size={15}/>{label}</button>)}</nav>
            </header>
            <div className="min-h-0 flex-1 overflow-y-auto bg-slate-50/50 dark:bg-slate-950/20">
              {sourceTab === "overview" && <div className="w-full max-w-[1180px] p-6"><h4 className="text-base font-semibold text-slate-950 dark:text-white">数据源介绍</h4><p className="mt-2 text-sm leading-6 text-slate-600 dark:text-slate-300">该数据源通过当前工具的字段树映射向 Agent 提供只读商品能力；业务字段由管理员逐项决定是否映射，凭据和原始响应仍留在服务端边界内。</p><dl className="mt-6 divide-y divide-slate-200 border-y border-slate-200 dark:divide-slate-700 dark:border-slate-700">{[
                ["Base URL",selectedSource.base_url,"font-mono break-all"],
                ["工具数量",`${selectedTools.length} 个`,"font-semibold tabular-nums"],
                ["访问方式","只读 GET",""],
                ["认证方式",selectedSource.authentication_type==="none"?"无需认证":"受保护凭据引用",""],
                ["请求超时",`${selectedSource.timeout_seconds} 秒`,"tabular-nums"],
              ].map(([label,value,className])=><div key={label} className="grid grid-cols-[180px_minmax(0,1fr)] items-baseline gap-4 py-3"><dt className="text-xs font-medium text-slate-500">{label}</dt><dd className={`text-[15px] font-semibold text-slate-950 dark:text-slate-100 ${className}`}>{value}</dd></div>)}</dl></div>}
              {sourceTab === "tools" && <div className="flex h-full min-h-0 flex-col">
                <div className="grid shrink-0 grid-cols-[minmax(0,1fr)_minmax(220px,320px)] items-center gap-3 border-b border-slate-200 bg-white px-5 py-3 dark:border-slate-700 dark:bg-slate-900"><div className="flex min-w-0 items-baseline gap-2"><h4 className="text-base font-semibold text-slate-950 dark:text-white">工具列表</h4><span className="rounded-full bg-slate-200/70 px-2 py-0.5 text-xs font-semibold tabular-nums text-slate-600">{selectedTools.length} 个</span></div><label className="relative block"><Search className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" size={14}/><input name="product_source_tool_search" aria-label="搜索工具" className="h-9 w-full rounded-lg border border-slate-200 bg-white pl-9 pr-3 text-sm outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/15" placeholder="搜索名称、ID 或路径" value={toolQuery} onChange={(event)=>setToolQuery(event.target.value)}/></label></div>
                <div className="min-h-0 flex-1 overflow-auto bg-white dark:bg-slate-900" data-testid="tool-table">
                  <div className="min-w-[920px]">
                    <div className="grid h-10 grid-cols-[minmax(150px,1fr)_minmax(220px,1.35fr)_minmax(220px,1.35fr)_92px_150px] items-center gap-4 border-b border-slate-200 bg-slate-50 px-4 text-xs font-semibold text-slate-500 dark:border-slate-700 dark:bg-slate-800"><span>工具名称</span><span>稳定 ID</span><span>请求</span><span>状态</span><span className="text-right">操作</span></div>
                    <div className="divide-y divide-slate-100 dark:divide-slate-800">{visibleTools.map(tool=><div key={tool.id} className="grid h-14 grid-cols-[minmax(150px,1fr)_minmax(220px,1.35fr)_minmax(220px,1.35fr)_92px_150px] items-center gap-4 px-4 text-sm hover:bg-slate-50/80 dark:hover:bg-slate-800/60" data-testid="tool-row">
                      <strong className="truncate font-medium text-slate-950 dark:text-white" title={tool.display_name}>{tool.display_name}</strong>
                      <code className="truncate text-xs text-slate-600 dark:text-slate-300" title={tool.stable_tool_name}>{tool.stable_tool_name}</code>
                      <code className="truncate text-xs text-slate-500" title={`${tool.method} ${tool.path_template}`}>{tool.method} {tool.path_template}</code>
                      <AgentStatusTag value={tool.enabled?"enabled":"disabled"}/>
                      <div className="flex justify-end gap-1.5"><button type="button" className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50" onClick={()=>openTool(tool)}>详情</button><button type="button" className="rounded-md bg-emerald-700 px-2.5 py-1.5 text-xs font-semibold text-white transition hover:bg-emerald-800 disabled:cursor-not-allowed disabled:opacity-50" disabled={!tool.enabled} onClick={()=>openToolDebug(tool)}>调试</button></div>
                    </div>)}</div>
                    {!visibleTools.length&&<div className="flex h-28 items-center justify-center text-sm text-slate-500">{selectedTools.length?"没有匹配的工具":"当前数据源还没有工具"}</div>}
                  </div>
                </div>
              </div>}
              {sourceTab === "settings" && <div className="w-full max-w-[1180px] p-6"><div className="flex items-center justify-between gap-3"><h4 className="text-base font-semibold text-slate-950 dark:text-white">设置</h4><button type="button" className={agentPrimaryButtonClass} onClick={()=>open(selectedSource)}><Settings2 size={15}/>编辑设置</button></div><dl className="mt-5 divide-y divide-slate-200 border-y border-slate-200">{[["Base URL",selectedSource.base_url],["认证方式",selectedSource.authentication_type==="none"?"无需认证":"受保护凭据引用（不回显 secret）"],["请求超时",`${selectedSource.timeout_seconds} 秒`],["当前版本",`v${selectedSource.version}`]].map(([label,value])=><div key={label} className="grid grid-cols-[180px_minmax(0,1fr)] items-baseline gap-4 py-3"><dt className="text-xs font-medium text-slate-500">{label}</dt><dd className="break-all text-[15px] font-semibold text-slate-950">{value}</dd></div>)}</dl><button type="button" disabled={sourceAction !== null} className="mt-6 inline-flex items-center gap-2 rounded-lg border border-rose-200 bg-white px-3 py-2 text-sm font-semibold text-rose-700 hover:bg-rose-50 disabled:cursor-wait disabled:opacity-55" onClick={()=>void action("delete",selectedSource)}><Trash2 size={15}/>{sourceAction?.id===selectedSource.id&&sourceAction.kind==="delete"?"正在删除…":"删除数据源"}</button></div>}
              {sourceTab === "health" && <div className="w-full max-w-[1180px] p-6"><h4 className="text-base font-semibold text-slate-950 dark:text-white">健康测试</h4><div className="mt-5 flex items-center justify-between gap-4 border-y border-slate-200 py-4"><div className="flex items-center gap-3"><span className={`h-2.5 w-2.5 rounded-full ${selectedSource.last_test_status==="healthy"?"bg-emerald-500":"bg-slate-300"}`}/><span className="text-[15px] font-semibold text-slate-950">{selectedSource.last_test_status==="healthy"?"最近一次工具执行成功":"暂无工具执行记录"}</span></div><button type="button" className={agentSecondaryButtonClass} onClick={()=>setSourceTab("tools")}>查看工具</button></div></div>}
            </div>
          </> : <div className="relative flex h-full items-center justify-center text-sm font-medium text-slate-500">{sourceListCollapsed&&<button type="button" className="absolute left-3 top-3 inline-flex h-10 w-10 items-center justify-center rounded-xl border border-slate-200 bg-white text-slate-500 shadow-sm transition hover:border-emerald-300 hover:text-emerald-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 dark:border-slate-700 dark:bg-slate-900" onClick={()=>setSourceListCollapsed(false)} aria-label="展开数据源列表" aria-expanded="false" title="展开数据源列表"><PanelLeftOpen size={17}/></button>}请选择或创建数据源</div>}
        </section>
      </div>
      {selectedTool && (
        <div
          className="agent-drawer-backdrop fixed inset-0 z-50 flex justify-end bg-slate-950/45"
          role="dialog"
          aria-modal="true"
          aria-label="工具定义详情"
          onMouseDown={(event) => { if (!toolSaving && event.target === event.currentTarget) setSelectedTool(null); }}
        >
          <aside className="agent-drawer-panel-right flex h-full w-[min(1180px,calc(100vw-48px))] max-w-none flex-col bg-white shadow-2xl dark:bg-slate-950">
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
                className="rounded p-2 hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-50"
                disabled={toolSaving}
                onClick={() => setSelectedTool(null)}
                aria-label="关闭工具详情"
              >
                <X size={18} />
              </button>
            </header>
            <ToolDefinitionToolbar toolTab={toolTab} saving={toolSaving} onTabChange={setToolTab} onCancel={()=>setSelectedTool(null)} onSave={()=>void saveTool()}/>
            <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-5">
              {toolTab==='basic' && <div className="grid gap-4 md:grid-cols-2">
                <label className="text-sm font-medium">
                  用户可读名称
                  <input
                    id="agent-tool-display-name"
                    name="tool_display_name"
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
                    id="agent-tool-path-template"
                    name="tool_path_template"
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
                    id="agent-tool-description"
                    name="tool_description"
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
                  <input id="agent-tool-method" name="tool_method" className={agentFieldClass} value="GET" disabled />
                </label>
                <label className="text-sm font-medium">
                  Timeout（秒）
                  <input
                    id="agent-tool-timeout"
                    name="tool_timeout"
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
                    id="agent-tool-enabled"
                    name="tool_enabled"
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
              {toolTab==='input' && (selectedTool.imported_from === "openapi" ? <MappedSchemaTree direction="input" schema={selectedTool.input_schema_json} mapping={selectedTool.field_mapping_json.input || {}} onSchemaChange={input_schema_json=>setSelectedTool(current=>current ? {...current,input_schema_json}:current)} onMappingChange={input=>setSelectedTool(current=>current ? {...current,field_mapping_json:{...current.field_mapping_json,input}}:current)} /> : <SchemaFieldTable schema={selectedTool.input_schema_json} modelVisible={selectedTool.model_visible_fields} debugVisible={selectedTool.debug_visible_fields} input />)}
              {toolTab==='output' && (selectedTool.imported_from === "openapi" ? <MappedSchemaTree direction="output" schema={selectedTool.output_schema_json} mapping={selectedTool.field_mapping_json.output || {}} onSchemaChange={output_schema_json=>setSelectedTool(current=>current ? {...current,output_schema_json}:current)} onMappingChange={output=>setSelectedTool(current=>current ? {...current,field_mapping_json:{...current.field_mapping_json,output}}:current)} /> : <SchemaFieldTable schema={selectedTool.output_schema_json} modelVisible={selectedTool.model_visible_fields} debugVisible={selectedTool.debug_visible_fields} />)}
              {toolTab==='debug' && <div className="space-y-4">
                <section className="space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <h4 className="font-semibold text-slate-950">输入参数</h4>
                      <p className="mt-1 text-xs text-slate-500">按当前 Schema 和受限映射逐项填写；提交前会校验必填项与字段类型。</p>
                    </div>
                    <button type="button" className={agentPrimaryButtonClass} disabled={debugBusy || !selectedTool.enabled} onClick={() => void runToolDebug()}>
                      <Play size={15} />{debugBusy ? "调试中…" : "运行工具调试"}
                    </button>
                  </div>
                  <ToolDebugForm schema={getToolDebugSchema(selectedTool)} values={debugFieldValues} errors={debugFieldErrors} onChange={(name,value)=>{setDebugFieldValues((current)=>({...current,[name]:value}));setDebugFieldErrors((current)=>{const next={...current};delete next[name];return next})}} />
                </section>
                <section>
                  <h4 className="mb-2 font-semibold text-slate-950">输出结果</h4>
                  {toolDebugResult ? <div className="space-y-3">
                    <p className="text-xs text-slate-500">{toolDebugResult.success ? "成功" : "失败"} · {toolDebugResult.latency_ms} ms · {toolDebugResult.error_code || "无错误码"} · 数据源 v{toolDebugResult.source_version}</p>
                    <SafeJsonViewer value={toolDebugResult.input} label="实际输入" />
                    <SafeJsonViewer value={toolDebugResult.output} label="受限映射结果" />
                  </div> : <p className="rounded-xl border border-dashed border-slate-300 p-5 text-sm text-slate-500">尚未运行工具调试。</p>}
                </section>
              </div>}
            </div>
          </aside>
        </div>
      )}
      {editing && (
        <div
          className="agent-drawer-backdrop fixed inset-0 z-50 flex justify-end bg-slate-950/45"
          role="dialog"
          aria-modal="true"
          onMouseDown={(event) => { if (event.target === event.currentTarget) setEditing(null); }}
        >
          <aside className="agent-drawer-panel-right flex h-full w-full max-w-2xl flex-col bg-white shadow-2xl dark:bg-slate-950">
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
              <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950">
                Endpoint、输入字段和输出字段的受限映射，请在保存数据源后进入各工具详情独立管理。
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
      {openApiImportOpen && <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/50 p-4" role="dialog" aria-modal="true" aria-label="导入 OpenAPI 工具" onMouseDown={(event)=>{if(event.target===event.currentTarget)setOpenApiImportOpen(false)}}>
        <section className="flex max-h-[92vh] w-full max-w-6xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl">
          <header className="flex items-center justify-between border-b border-slate-200 px-6 py-4"><div><h3 className="text-lg font-semibold text-slate-950">导入 OpenAPI 工具</h3><p className="mt-1 text-sm text-slate-500">选择要导入的 GET 接口，并指定商品核心能力。</p></div><button type="button" className="rounded-lg p-2 hover:bg-slate-100" onClick={()=>setOpenApiImportOpen(false)} aria-label="关闭 OpenAPI 导入"><X size={18}/></button></header>
          <div className="grid min-h-0 flex-1 overflow-y-auto lg:grid-cols-[0.82fr_1.18fr]">
            <section className="space-y-4 border-b border-slate-200 p-5 lg:border-b-0 lg:border-r"><h4 className="text-sm font-semibold text-slate-900">OpenAPI 文档</h4><label className="block text-xs font-medium text-slate-600">openapi.json 文件<input ref={openApiFileRef} type="file" accept=".json,application/json" className={`${agentFieldClass} mt-1`} /></label><textarea aria-label="OpenAPI JSON" className={`${agentFieldClass} min-h-52 font-mono text-xs leading-5`} value={openApiText} onChange={event=>setOpenApiText(event.target.value)} placeholder="也可以直接粘贴 openapi.json"/><button type="button" className={`${agentSecondaryButtonClass} w-full justify-center`} onClick={()=>void parseSelectedOpenApi()}><FileJson2 size={15}/>解析 GET 接口</button></section>
            <section className="space-y-5 p-5"><div className="grid gap-3 md:grid-cols-2"><label className="text-xs font-medium text-slate-600">导入位置<select className={agentFieldClass} value={openApiMode} onChange={event=>setOpenApiMode(event.target.value as "new"|"append")}><option value="append">替换已有数据源工具</option><option value="new">创建新数据源</option></select></label>{openApiMode==="append"?<label className="text-xs font-medium text-slate-600">目标数据源<select className={agentFieldClass} value={openApiSourceId||""} onChange={event=>setOpenApiSourceId(Number(event.target.value)||null)}><option value="">选择数据源</option>{items.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}</select></label>:<><label className="text-xs font-medium text-slate-600">数据源名称<input className={agentFieldClass} value={openApiName} onChange={event=>setOpenApiName(event.target.value)}/></label><label className="text-xs font-medium text-slate-600 md:col-span-2">Base URL<input className={agentFieldClass} value={openApiBaseUrl} onChange={event=>setOpenApiBaseUrl(event.target.value)}/></label></>}</div>
              <div><div className="mb-2 flex items-center justify-between"><h4 className="text-sm font-semibold text-slate-900">选择工具</h4><span className="text-xs font-medium tabular-nums text-slate-500">已选 {openApiSelectedOperationIds.length}</span></div><div className="max-h-48 overflow-y-auto rounded-lg border border-slate-200"><div className="min-w-[620px] divide-y divide-slate-100">{openApiOperations.map(operation=><label key={operation.operation_id} className="grid h-11 cursor-pointer grid-cols-[24px_minmax(150px,1fr)_minmax(210px,1.3fr)] items-center gap-3 px-3 text-sm hover:bg-slate-50"><input type="checkbox" checked={openApiSelectedOperationIds.includes(operation.operation_id)} onChange={(event)=>setOpenApiSelectedOperationIds(current=>event.target.checked?[...new Set([...current,operation.operation_id])]:current.filter(id=>id!==operation.operation_id))}/><span className="truncate font-medium text-slate-900" title={operation.display_name}>{operation.display_name}</span><code className="truncate text-xs text-slate-500" title={`GET ${operation.path_template}`}>GET {operation.path_template}</code></label>)}</div>{!openApiOperations.length&&<div className="flex h-20 items-center justify-center text-sm text-slate-500">请先解析 OpenAPI 文档</div>}</div></div>
              <div><h4 className="mb-2 text-sm font-semibold text-slate-900">核心能力映射</h4><div className="divide-y divide-slate-100 rounded-lg border border-slate-200">{(Object.entries(capabilityMeta) as Array<[Capability,typeof capabilityMeta[Capability]]>).map(([capability,meta])=><label key={capability} className="grid gap-2 px-3 py-3 md:grid-cols-[170px_minmax(0,1fr)] md:items-center"><span><strong className="block text-sm font-medium text-slate-900">{meta.title}</strong><code className="text-[11px] text-slate-500">{meta.stableName}</code></span><select aria-label={`${meta.title}接口`} className="h-9 w-full rounded-lg border border-slate-300 bg-white px-3 text-sm outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/15" value={openApiAssignments[capability]} onChange={event=>{const value=event.target.value;setOpenApiAssignments(current=>({...current,[capability]:value}));if(value)setOpenApiSelectedOperationIds(current=>[...new Set([...current,value])]);}}><option value="">选择一个已解析的 GET 接口</option>{openApiOperations.map(operation=><option key={operation.operation_id} value={operation.operation_id}>GET {operation.path_template} · {operation.display_name}</option>)}</select></label>)}</div></div>
            </section>
          </div>
          {openApiError&&<SafeErrorPanel title="OpenAPI 操作未完成" detail={openApiError} code="openapi_request_failed"/>}
          <footer className="flex items-center justify-between gap-3 border-t border-slate-200 px-6 py-4"><p className="text-xs text-slate-500">只读 GET · owner scope · SSRF 防护</p><div className="flex gap-2"><button type="button" className={agentSecondaryButtonClass} onClick={()=>setOpenApiImportOpen(false)}>取消</button><button type="button" className={agentPrimaryButtonClass} disabled={!openApiOperations.length||Object.values(openApiAssignments).some(value=>!value)||new Set(Object.values(openApiAssignments)).size!==3||Object.values(openApiAssignments).some(value=>!openApiSelectedOperationIds.includes(value))||(openApiMode==="append"&&!openApiSourceId)} onClick={()=>void submitOpenApiImport()}><Save size={15}/>导入 {openApiSelectedOperationIds.length} 个工具</button></div></footer>
        </section>
      </div>}
    </div>
  );
}
