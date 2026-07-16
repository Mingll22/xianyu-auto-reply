import { useCallback, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import {
  AlertCircle,
  ArrowRight,
  BadgeCheck,
  CheckCircle2,
  ChevronDown,
  CircleDollarSign,
  Loader2,
  RefreshCw,
  Save,
  ShieldCheck,
  Truck,
  Undo2,
} from "lucide-react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import {
  getAgentCredentials,
  getAgentRuns,
  getAgentSettings,
  getAgentToolGroups,
  getBusinessPromptTemplate,
  getPricingPolicy,
  getSafetyPolicy,
  getProductCatalogCategories,
  getProductCatalogHealth,
  getProductCatalogProduct,
  getProductCatalogProducts,
  getProductSources,
  updateAgentSettings,
  updateAgentToolPermission,
  updatePricingPolicy,
  updateSafetyPolicy,
  type AgentCredential,
  type AgentSettings,
  type AgentToolGroup,
  type PricingPolicy,
  type PricingPolicyInput,
  type ProtectedCostField,
  type SafetyPolicy,
  type ProductCatalogHealth,
  type ProductSource,
} from "@/api/agent";
import { getApiErrorMessage } from "@/utils/apiError";
import { CredentialManager } from "./AgentCredentialPage";
import {
  AgentPageHeader,
  AgentPageShell,
  AgentSectionCard,
  AgentStatusTag,
  SafeErrorPanel,
  SectionHelp,
  agentFieldClass,
  agentPrimaryButtonClass,
  agentSecondaryButtonClass,
} from "./AgentPageLayout";
import { ProductSourceManager } from "./ProductSourceManager";

const PRODUCT_TOOLS = [
  ["product.list_categories", "读取商品分类"],
  ["product.search_products", "搜索真实商品"],
  ["product.get_product_detail", "读取商品详情"],
] as const;

function useConfiguration() {
  const [settings, setSettings] = useState<AgentSettings | null>(null);
  const [credentials, setCredentials] = useState<AgentCredential[]>([]);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(async () => {
    try {
      const [nextSettings, nextCredentials] = await Promise.all([
        getAgentSettings(),
        getAgentCredentials(),
      ]);
      setSettings(nextSettings);
      setCredentials(nextCredentials);
      setError(null);
    } catch (cause) {
      setError(getApiErrorMessage(cause, "当前用户配置加载失败"));
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);
  return { settings, credentials, error, load, setSettings };
}

export function AgentModelPage() {
  const state = useConfiguration();
  const [form, setForm] = useState({
    base_url: "",
    default_model: "",
    temperature: 0.2,
    max_tokens: 1000,
  });
  const [message, setMessage] = useState<string | null>(null);
  useEffect(() => {
    if (state.settings)
      setForm({
        base_url: state.settings.base_url,
        default_model: state.settings.default_model,
        temperature: state.settings.temperature,
        max_tokens: state.settings.max_tokens,
      });
  }, [state.settings]);
  const save = async () => {
    try {
      state.setSettings(await updateAgentSettings(form));
      setMessage("模型设置已保存。");
    } catch (cause) {
      setMessage(getApiErrorMessage(cause, "模型设置保存失败"));
    }
  };
  const activeCredential = state.credentials.find((item) => item.active);
  const modelAvailable = Boolean(
    state.settings?.base_url &&
    state.settings?.default_model &&
    activeCredential?.enabled,
  );
  return (
    <AgentPageShell>
      <AgentPageHeader
        eyebrow="配置"
        title="模型与凭据"
        description="模型配置与自动触发彼此独立；保存本页不会改变 Agent 启用状态。"
      />
      {state.error && (
        <SafeErrorPanel
          title="配置加载未完成"
          detail={state.error}
          code="agent_model_load_failed"
        />
      )}
      {state.settings && (
        <AgentSectionCard>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <h2 className="font-semibold">模型运行设置</h2>
              <span
                className={`text-sm font-semibold ${modelAvailable ? "text-emerald-700" : "text-amber-700"}`}
              >
                模型配置：{modelAvailable ? "可用" : "异常"}
              </span>
              <span
                className={`text-sm font-semibold ${activeCredential?.last_test_status === "healthy" ? "text-emerald-700" : "text-amber-700"}`}
              >
                Credential：
                {activeCredential?.last_test_status === "healthy"
                  ? "健康"
                  : "异常"}
              </span>
            </div>
            <button
              type="button"
              className={agentPrimaryButtonClass}
              onClick={() => void save()}
            >
              <Save size={16} />
              保存模型设置
            </button>
          </div>
          <div className="mt-4 grid gap-4 md:grid-cols-2 xl:grid-cols-4">
            <label className="text-sm font-medium">
              Provider Base URL
              <input
                id="agent-provider-base-url"
                name="base_url"
                className={agentFieldClass}
                value={form.base_url}
                onChange={(event) =>
                  setForm((value) => ({
                    ...value,
                    base_url: event.target.value,
                  }))
                }
              />
            </label>
            <label className="text-sm font-medium">
              模型
              <input
                id="agent-default-model"
                name="default_model"
                className={agentFieldClass}
                value={form.default_model}
                onChange={(event) =>
                  setForm((value) => ({
                    ...value,
                    default_model: event.target.value,
                  }))
                }
              />
            </label>
            <label className="text-sm font-medium">
              Temperature
              <input
                id="agent-temperature"
                name="temperature"
                className={agentFieldClass}
                type="number"
                min="0"
                max="2"
                step="0.1"
                value={form.temperature}
                onChange={(event) =>
                  setForm((value) => ({
                    ...value,
                    temperature: Number(event.target.value),
                  }))
                }
              />
            </label>
            <label className="text-sm font-medium">
              Max tokens
              <input
                id="agent-max-tokens"
                name="max_tokens"
                className={agentFieldClass}
                type="number"
                min="1"
                value={form.max_tokens}
                onChange={(event) =>
                  setForm((value) => ({
                    ...value,
                    max_tokens: Number(event.target.value),
                  }))
                }
              />
            </label>
          </div>
          {message && (
            <p className="mt-4 text-sm text-slate-600 dark:text-slate-300">
              {message}
            </p>
          )}
        </AgentSectionCard>
      )}
      <CredentialManager />
    </AgentPageShell>
  );
}

export function AgentReplyPolicyPage() {
  const state = useConfiguration();
  const [template, setTemplate] = useState("");
  const [prompt, setPrompt] = useState("");
  const [maxRounds, setMaxRounds] = useState(3);
  const [maxProducts, setMaxProducts] = useState(3);
  const [groups, setGroups] = useState<AgentToolGroup[]>([]);
  const [saving, setSaving] = useState(false);
  const [permissionSaving, setPermissionSaving] = useState<number | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const loadGroups = useCallback(
    () =>
      getAgentToolGroups()
        .then(setGroups)
        .catch((cause) =>
          setMessage(getApiErrorMessage(cause, "工具调用权限加载失败")),
        ),
    [],
  );
  useEffect(() => {
    void getBusinessPromptTemplate()
      .then((result) => setTemplate(result.template))
      .catch(() => undefined);
    void loadGroups();
  }, [loadGroups]);
  useEffect(() => {
    if (!state.settings) return;
    setPrompt(state.settings.system_prompt);
    setMaxRounds(state.settings.max_tool_rounds || 3);
    setMaxProducts(state.settings.max_grounded_products || 3);
  }, [state.settings]);
  const save = async () => {
    try {
      setSaving(true);
      const next = await updateAgentSettings({
        system_prompt: prompt,
        max_tool_rounds: maxRounds,
        max_grounded_products: maxProducts,
      });
      state.setSettings(next);
      setMessage(`业务规则系统指令已保存为 v${next.prompt_version}。`);
    } catch (cause) {
      setMessage(getApiErrorMessage(cause, "回复策略保存失败"));
    } finally {
      setSaving(false);
    }
  };
  const savePermission = async (
    group: AgentToolGroup,
    allowAll: boolean,
    overrides: Record<string, boolean>,
  ) => {
    try {
      setPermissionSaving(group.id);
      await updateAgentToolPermission(group.id, {
        allow_all: allowAll,
        tool_overrides: overrides,
      });
      await Promise.all([loadGroups(), state.load()]);
      setMessage("工具调用权限已保存，Runtime 已刷新。");
    } catch (cause) {
      setMessage(getApiErrorMessage(cause, "工具调用权限保存失败"));
    } finally {
      setPermissionSaving(null);
    }
  };
  return (
    <AgentPageShell workspace>
      <div className="flex h-full min-h-0 flex-col gap-4">
      <AgentPageHeader
        eyebrow="配置"
        title="回复策略"
        description="业务语气、事实约束与手动运行策略；平台安全规则仅在服务端组合。"
      />
      {state.error && (
        <SafeErrorPanel
          title="策略加载未完成"
          detail={state.error}
          code="agent_policy_load_failed"
        />
      )}
      <div className="grid min-h-0 flex-1 gap-4 xl:grid-cols-[minmax(0,2fr)_minmax(420px,1fr)]">
        <AgentSectionCard className="flex min-h-0 flex-col">
          <div className="flex items-center justify-between gap-3">
            <div className="flex items-center gap-1.5">
              <h2 className="font-semibold">业务规则系统指令</h2>
              <SectionHelp label="业务规则系统指令帮助">
                用于定义客服语气与业务边界；平台安全规则和脱敏逻辑无法由此覆盖。
              </SectionHelp>
            </div>
            <span className="text-xs text-slate-500">{prompt.length} 字符</span>
          </div>
          <textarea
            id="agent-business-rules"
            name="business_rules_system_instruction"
            aria-label="业务规则系统指令"
            className={`${agentFieldClass} mt-4 min-h-[360px] flex-1 resize-none leading-6`}
            value={prompt}
            onChange={(event) => setPrompt(event.target.value)}
          />
          <div className="mt-3 flex items-center justify-between gap-3">
            <button
              type="button"
              className={agentSecondaryButtonClass}
              disabled={!template}
              onClick={() => setPrompt(template)}
            >
              <ShieldCheck size={16} />
              使用客户问答推荐模板
            </button>
            <button
              type="button"
              className={agentPrimaryButtonClass}
              onClick={() => void save()}
              disabled={saving || !prompt.trim()}
            >
              {saving ? (
                <Loader2 className="animate-spin" size={16} />
              ) : (
                <Save size={16} />
              )}
              保存回复策略
            </button>
          </div>
        </AgentSectionCard>
        <div className="grid min-h-0 min-w-0 gap-4 xl:grid-rows-[minmax(170px,1fr)_minmax(0,2fr)]">
          <AgentSectionCard className="min-h-0 overflow-auto">
            <h2 className="font-semibold">运行行为</h2>
            <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-5 gap-y-3 text-sm">
              <dt className="text-slate-500">Agent 状态</dt>
              <dd className="font-semibold">
                {state.settings?.enabled ? "启用" : "停用"}
              </dd>
              <dt className="text-slate-500">触发方式</dt>
              <dd className="font-semibold">
                {state.settings?.trigger_mode === "incoming_draft"
                  ? "生成草稿"
                  : "手动调试"}
              </dd>
              <dt className="self-center text-slate-500">最大工具轮次</dt>
              <dd>
                <input
                  id="agent-max-tool-rounds"
                  name="max_tool_rounds"
                  aria-label="最大工具轮次"
                  className={`${agentFieldClass} mt-0 py-1.5`}
                  type="number"
                  min="2"
                  max="3"
                  value={maxRounds}
                  onChange={(event) => setMaxRounds(Number(event.target.value))}
                />
              </dd>
              <dt className="self-center text-slate-500">商品展示上限</dt>
              <dd>
                <input
                  id="agent-max-grounded-products"
                  name="max_grounded_products"
                  aria-label="商品展示上限"
                  className={`${agentFieldClass} mt-0 py-1.5`}
                  type="number"
                  min="1"
                  max="5"
                  value={maxProducts}
                  onChange={(event) =>
                    setMaxProducts(Number(event.target.value))
                  }
                />
              </dd>
            </dl>
          </AgentSectionCard>
          <AgentSectionCard className="flex min-h-0 flex-col overflow-hidden p-0">
            <div className="shrink-0 border-b border-slate-200 px-5 py-4 dark:border-slate-700"><div className="flex items-center justify-between gap-3"><h2 className="font-semibold">工具调用权限</h2><span className="rounded-full bg-slate-100 px-2.5 py-1 text-[11px] font-semibold text-slate-500">{groups.reduce((sum,group)=>sum+group.tools.length,0)} 个工具</span></div></div>
            {groups.length === 0 ? (
              <p className="m-5 text-sm text-amber-700">
                尚无已迁移的数据源工具组。
              </p>
            ) : (
              <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4">{groups.map((group) => (
                <ToolGroupPermission
                  key={group.id}
                  group={group}
                  saving={permissionSaving === group.id}
                  onSave={savePermission}
                />
              ))}</div>
            )}
          </AgentSectionCard>
        </div>
      </div>
      {message && (
        <p className="shrink-0 rounded-xl border border-slate-200 bg-white px-4 py-2 text-sm text-slate-600 shadow-sm dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300">{message}</p>
      )}
      </div>
    </AgentPageShell>
  );
}

function ToolGroupPermission({
  group,
  saving,
  onSave,
}: {
  group: AgentToolGroup;
  saving: boolean;
  onSave: (
    group: AgentToolGroup,
    allowAll: boolean,
    overrides: Record<string, boolean>,
  ) => void;
}) {
  const [allowAll, setAllowAll] = useState(group.allow_all);
  const [overrides, setOverrides] = useState(group.tool_overrides);
  const [expanded, setExpanded] = useState(true);
  useEffect(() => {
    setAllowAll(group.allow_all);
    setOverrides(group.tool_overrides);
  }, [group]);
  return (
    <div className="flex min-h-full flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-700 dark:bg-slate-900">
      <div className="flex min-h-14 items-center justify-between gap-3 bg-[linear-gradient(135deg,#f0fdf4,#f0f9ff)] px-3.5 py-2 dark:bg-slate-800">
        <button type="button" className="flex min-w-0 flex-1 items-center gap-3 text-left" aria-expanded={expanded} onClick={()=>setExpanded((value)=>!value)}>
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-white text-emerald-700 shadow-sm"><ChevronDown className={`transition ${expanded?'':'-rotate-90'}`} size={15}/></span>
          <span className="min-w-0"><strong className="block truncate text-sm text-slate-900 dark:text-white">{group.name}</strong><span className="text-[11px] font-medium text-slate-500">{group.active&&group.enabled?`${group.tools.length} 个可授权工具`:'工具组未激活'}</span></span>
        </button>
        <label className={`flex shrink-0 items-center gap-2 rounded-lg border px-2.5 py-1.5 text-xs font-bold transition ${allowAll?'border-emerald-300 bg-white text-emerald-800':'border-slate-200 bg-white/70 text-slate-600'}`}>
          <input id={`agent-tool-group-${group.id}-allow-all`} name={`tool_group_${group.id}_allow_all`} className="sr-only" type="checkbox" checked={allowAll} disabled={!group.active||!group.enabled} onChange={(event)=>setAllowAll(event.target.checked)}/>
          <span className={`flex h-4 w-4 items-center justify-center rounded border ${allowAll?'border-emerald-600 bg-emerald-600 text-white':'border-slate-300'}`}>{allowAll&&<CheckCircle2 size={11}/>}</span>全选
        </label>
      </div>
      {expanded&&<div className="divide-y divide-slate-100 border-t border-slate-200 dark:divide-slate-700 dark:border-slate-700">
        {group.tools.map((tool) => (
          <label className="flex min-h-11 items-center gap-3 px-3.5 py-2 text-sm transition hover:bg-slate-50 dark:hover:bg-slate-800" key={tool.id}>
            <input
              id={`agent-tool-${tool.id}-allowed`}
              name={`tool_${tool.id}_allowed`}
              className="h-4 w-4 accent-emerald-600"
              type="checkbox"
              disabled={
                allowAll || !group.active || !group.enabled || !tool.enabled
              }
              checked={allowAll || overrides[tool.stable_tool_name] === true}
              onChange={(event) =>
                setOverrides((current) => ({
                  ...current,
                  [tool.stable_tool_name]: event.target.checked,
                }))
              }
            />
            <span className="min-w-0 flex-1 truncate font-semibold text-slate-800 dark:text-slate-100">{tool.display_name}</span>
            <span className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-bold ${tool.read_only?'bg-sky-50 text-sky-700':'bg-amber-50 text-amber-700'}`}>{tool.read_only?'只读':'可写'}</span>
            <code className="min-w-0 max-w-[48%] flex-1 truncate text-right text-[11px] text-slate-500">{tool.stable_tool_name}</code>
          </label>
        ))}
      </div>}
      <div className="mt-auto flex justify-end border-t border-slate-100 bg-slate-50/70 px-3.5 py-2.5 dark:border-slate-700 dark:bg-slate-800/60"><button
        type="button"
        className={agentSecondaryButtonClass}
        disabled={saving || !group.active || !group.enabled}
        onClick={() => onSave(group, allowAll, overrides)}
      >
        {saving ? (
          <Loader2 className="animate-spin" size={14} />
        ) : (
          <Save size={14} />
        )}
        保存工具权限
      </button></div>
    </div>
  );
}

export function AgentProductSourcesPage() {
  return (
    <AgentPageShell>
      <AgentPageHeader
        eyebrow="商品能力"
        title="商品数据源"
        description="为当前用户声明式映射并测试真实库存服务；不会创建通用 HTTP Tool。"
      />
      <ProductSourceManager />
    </AgentPageShell>
  );
}

function PricingMetricField({label,name,value,onChange,suffix}:{label:string;name:string;value:string;onChange:(value:string)=>void;suffix:string}) {
  return <label className="group block min-w-0"><span className="mb-1.5 block text-xs font-semibold text-slate-600">{label}</span><span className="flex h-11 items-center overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm transition group-focus-within:border-emerald-400 group-focus-within:ring-2 group-focus-within:ring-emerald-500/10"><input name={name} className="min-w-0 flex-1 border-0 bg-transparent px-3 text-sm font-semibold tabular-nums text-slate-900 outline-none" type="number" min="0" step="0.01" value={value} onChange={(event)=>onChange(event.target.value)}/><span className="flex h-full min-w-10 items-center justify-center border-l border-slate-100 bg-slate-50 px-2 text-xs font-semibold text-slate-500">{suffix}</span></span></label>
}

function PolicySelect({label,name,value,onChange,children}:{label:string;name:string;value:string;onChange:(value:string)=>void;children:ReactNode}) {
  return <label className="group block min-w-0"><span className="mb-1.5 block text-xs font-semibold text-slate-600">{label}</span><span className="relative block"><select name={name} className="h-11 w-full appearance-none rounded-xl border border-slate-200 bg-white px-3 pr-9 text-sm font-semibold text-slate-800 shadow-sm outline-none transition group-focus-within:border-emerald-400 group-focus-within:ring-2 group-focus-within:ring-emerald-500/10" value={value} onChange={(event)=>onChange(event.target.value)}>{children}</select><ChevronDown className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-slate-400" size={15}/></span></label>
}

export function AgentPricingPage() {
  const [policy, setPolicy] = useState<PricingPolicy | null>(null);
  const [form, setForm] = useState<Record<string, string | boolean | string[]>>({
    enabled: false,
    selected_cost_fields: ["recprice", "costprice", "dprecprice", "preprice"],
    minimum_profit_rate: "10",
    target_profit_rate_min: "20",
    target_profit_rate_max: "30",
    min_absolute_profit: "50",
    shipping_cost: "0",
    fixed_shipping: "",
    shipping_policy: "unconfirmed",
    shipping_bearer: "unconfirmed",
    dispatch_policy: "unconfirmed",
    after_sales_policy: "manual_confirmation",
    return_policy: "manual_confirmation",
    initial_target: "30",
    counter_target: "20",
    final_target: "10",
    max_rounds: "2",
    below_floor_action: "manual_review",
    quote_ttl: "15",
    price_freshness: "24",
  });
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  useEffect(() => {
    void getPricingPolicy()
      .then((value) => {
        setPolicy(value);
        if (!value) return;
        setForm({
          enabled: value.enabled,
          selected_cost_fields: value.selected_cost_fields_json,
          minimum_profit_rate:
            value.minimum_profit_rate_bps == null
              ? ""
              : String(value.minimum_profit_rate_bps / 100),
          target_profit_rate_min:
            value.target_profit_rate_min_bps == null
              ? ""
              : String(value.target_profit_rate_min_bps / 100),
          target_profit_rate_max:
            value.target_profit_rate_max_bps == null
              ? ""
              : String(value.target_profit_rate_max_bps / 100),
          min_absolute_profit: String(value.min_absolute_profit_fen / 100),
          shipping_cost:
            value.shipping_cost_fen == null
              ? ""
              : String(value.shipping_cost_fen / 100),
          fixed_shipping:
            value.fixed_shipping_fen == null
              ? ""
              : String(value.fixed_shipping_fen / 100),
          shipping_policy: value.shipping_policy,
          shipping_bearer: value.shipping_bearer,
          dispatch_policy: value.dispatch_policy,
          after_sales_policy: value.after_sales_policy,
          return_policy: value.return_policy,
          initial_target: String((value.initial_markup_bps ?? value.initial_target_margin_bps) / 100),
          counter_target: String((value.counter_markup_bps ?? value.counter_target_margin_bps) / 100),
          final_target: String((value.final_markup_bps ?? value.final_target_margin_bps) / 100),
          max_rounds: String(value.max_auto_negotiation_rounds),
          below_floor_action: value.below_floor_action,
          quote_ttl: String(value.quote_ttl_seconds / 60),
          price_freshness: String(value.price_freshness_seconds / 3600),
        });
      })
      .catch((cause) =>
        setError(getApiErrorMessage(cause, "价格策略状态加载失败")),
      );
  }, []);
  const text = (key: string) => String(form[key] ?? "");
  const number = (key: string, scale = 1) =>
    text(key) === "" ? null : Math.round(Number(text(key)) * scale);
  const selected = form.selected_cost_fields as ProtectedCostField[];
  const shippingPolicy = text("shipping_policy");
  const completeKeys = ["minimum_profit_rate","target_profit_rate_min","target_profit_rate_max","min_absolute_profit","initial_target","counter_target","final_target","max_rounds","quote_ttl","price_freshness",...(shippingPolicy==="seller_paid"?["shipping_cost"]:[])];
  const complete = selected.length > 0 && completeKeys.every((key) => text(key) !== "" && Number.isFinite(Number(text(key))));
  const save = async () => {
    if (!complete) {
      setMessage("请完整填写正式业务参数；在此之前价格策略保持禁用。");
      return;
    }
    const payload: PricingPolicyInput = {
      enabled: Boolean(form.enabled),
      currency: "CNY",
      pricing_basis_mode: "cost_markup_v1",
      selected_cost_fields_json: selected,
      cost_aggregation_rule: "max_positive",
      cost_mapping_name: "protected_cost_candidates_v1",
      minimum_profit_rate_bps: number("minimum_profit_rate", 100),
      target_profit_rate_min_bps: number("target_profit_rate_min", 100),
      target_profit_rate_max_bps: number("target_profit_rate_max", 100),
      shipping_cost_fen: shippingPolicy === "seller_paid" ? number("shipping_cost", 100) : 0,
      shipping_included: shippingPolicy === "free_shipping" || shippingPolicy === "seller_paid",
      min_absolute_profit_fen: number("min_absolute_profit", 100)!,
      initial_target_margin_bps: number("initial_target", 100)!,
      counter_target_margin_bps: number("counter_target", 100)!,
      final_target_margin_bps: number("final_target", 100)!,
      initial_markup_bps: number("initial_target", 100),
      counter_markup_bps: number("counter_target", 100),
      final_markup_bps: number("final_target", 100),
      max_auto_negotiation_rounds: number("max_rounds")!,
      below_floor_action: text("below_floor_action") as "reject"|"manual_review",
      invalid_price_action: "manual_review",
      shipping_policy: shippingPolicy as PricingPolicyInput["shipping_policy"],
      shipping_bearer: (shippingPolicy === "buyer_paid" ? "buyer" : shippingPolicy === "free_shipping" || shippingPolicy === "seller_paid" ? "seller" : "unconfirmed") as PricingPolicyInput["shipping_bearer"],
      fixed_shipping_fen: shippingPolicy === "buyer_paid" ? number("fixed_shipping", 100) : null,
      dispatch_policy: text("dispatch_policy") as PricingPolicyInput["dispatch_policy"],
      after_sales_policy: text("after_sales_policy") as PricingPolicyInput["after_sales_policy"],
      return_policy: text("return_policy") as PricingPolicyInput["return_policy"],
      quote_ttl_seconds: number("quote_ttl", 60)!,
      price_freshness_seconds: number("price_freshness", 3600)!,
      max_quantity: 100,
    };
    try {
      setSaving(true);
      const next = await updatePricingPolicy(payload);
      setPolicy(next);
      setMessage(`价格策略已保存为 v${next.version}。`);
    } catch (cause) {
      setMessage(getApiErrorMessage(cause, "价格策略保存失败"));
    } finally {
      setSaving(false);
    }
  };
  const set = (key: string, value: string | boolean | string[]) =>
    setForm((current) => ({ ...current, [key]: value }));
  return (
    <AgentPageShell>
      <AgentPageHeader
        eyebrow="配置"
        title="销售策略"
        actions={<div className="flex flex-wrap items-center justify-end gap-2">
          <SectionHelp label="销售策略说明">公开政策可进入 Agent 上下文；成本、利润、硬底价和计算过程始终只在服务端受保护边界内使用。</SectionHelp>
          <label className={`group flex h-10 items-center gap-3 rounded-xl border px-3 shadow-sm transition ${complete?'cursor-pointer border-slate-200 bg-white hover:border-emerald-300':'cursor-not-allowed border-slate-200 bg-slate-50 opacity-60'}`}>
            <span className="text-right"><span className="block text-[10px] font-bold uppercase tracking-wide text-slate-400">自动报价</span><span className={`block text-xs font-bold ${form.enabled?'text-emerald-700':'text-slate-600'}`}>{form.enabled?'已启用':'未启用'}</span></span>
            <input id="agent-pricing-enabled" name="pricing_enabled" type="checkbox" className="peer sr-only" checked={Boolean(form.enabled)} disabled={!complete} onChange={(event)=>set("enabled",event.target.checked)}/>
            <span className="relative h-6 w-11 rounded-full bg-slate-200 transition peer-checked:bg-emerald-600 peer-checked:[&>span]:translate-x-5 peer-focus-visible:ring-2 peer-focus-visible:ring-emerald-500 peer-focus-visible:ring-offset-2"><span className="absolute left-1 top-1 h-4 w-4 rounded-full bg-white shadow-sm transition"/></span>
          </label>
          <button type="button" className={agentPrimaryButtonClass} disabled={saving||!complete} onClick={()=>void save()}>{saving?<Loader2 className="animate-spin" size={16}/>:<Save size={16}/>}保存销售策略</button>
        </div>}
      />
      {message&&<div className="rounded-xl border border-slate-200 bg-white px-4 py-2.5 text-sm font-medium text-slate-700 shadow-sm dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200">{message}</div>}
      {error && (
        <SafeErrorPanel
          title="价格策略加载未完成"
          detail={error}
          code="pricing_policy_load_failed"
        />
      )}
      <AgentSectionCard className="grid gap-5 xl:grid-cols-[250px_minmax(0,1fr)]">
        <div className="xl:border-r xl:border-slate-100 xl:pr-5"><div className="flex items-center gap-2"><span className="flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-50 text-emerald-700"><CircleDollarSign size={17}/></span><h2 className="font-bold">利润设置</h2><SectionHelp label="价格公式说明">最低售价由服务端使用受保护成本、最低利润与履约成本计算；各阶段目标报价不得低于硬底价。</SectionHelp></div><div className="mt-3"><AgentStatusTag value={policy?.enabled?"enabled":"disabled"}/></div><p className="mt-3 text-xs leading-5 text-slate-500">配置成本语义与利润边界。实际成本和硬底价始终留在服务端。</p></div>
        <div className="min-w-0">
          {!complete&&<div className="mb-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs font-medium leading-5 text-amber-900">参数尚未齐全，自动报价保持禁用且不会输出数字报价。</div>}
          <fieldset>
            <legend className="text-sm font-medium">受保护成本候选字段</legend>
            <div className="mt-2 flex flex-wrap gap-2">{(["recprice","costprice","dprecprice","preprice"] as ProtectedCostField[]).map((field) => {const active=selected.includes(field);return <label key={field} className={`flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2 text-xs font-semibold shadow-sm transition ${active?'border-emerald-300 bg-emerald-50 text-emerald-800':'border-slate-200 bg-white text-slate-600 hover:border-slate-300'}`}><input className="sr-only" type="checkbox" checked={active} onChange={(event) => set("selected_cost_fields", event.target.checked ? [...selected,field] : selected.filter((item) => item !== field))}/><span className={`flex h-4 w-4 items-center justify-center rounded border ${active?'border-emerald-600 bg-emerald-600 text-white':'border-slate-300'}`}>{active&&<CheckCircle2 size={11}/>}</span><code>{field}</code></label>})}</div>
          </fieldset>
          <div className="mt-4 grid gap-3 md:grid-cols-2 xl:grid-cols-4">
            <PricingMetricField name="minimum_profit_rate" label="最低利润率" suffix="%" value={text("minimum_profit_rate")} onChange={(value)=>set("minimum_profit_rate",value)}/>
            <PricingMetricField name="target_profit_rate_min" label="目标利润率下限" suffix="%" value={text("target_profit_rate_min")} onChange={(value)=>set("target_profit_rate_min",value)}/>
            <PricingMetricField name="target_profit_rate_max" label="目标利润率上限" suffix="%" value={text("target_profit_rate_max")} onChange={(value)=>set("target_profit_rate_max",value)}/>
            <PricingMetricField name="min_absolute_profit" label="最低绝对利润" suffix="元" value={text("min_absolute_profit")} onChange={(value)=>set("min_absolute_profit",value)}/>
          </div>
        </div>
      </AgentSectionCard>
      <AgentSectionCard className="grid gap-5 xl:grid-cols-[250px_minmax(0,1fr)]">
        <div className="xl:border-r xl:border-slate-100 xl:pr-5"><div className="flex items-center gap-2"><h2 className="font-bold">砍价策略</h2><SectionHelp label="砍价安全边界">模型不能绕过硬底价；价格缺失、过期或异常一律进入人工确认。</SectionHelp></div><p className="mt-3 text-xs leading-5 text-slate-500">设置报价阶段和自动协商次数，触及硬底价时立即执行保守动作。</p></div>
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-5"><PricingMetricField name="initial_target" label="首次报价" suffix="%" value={text("initial_target")} onChange={(value)=>set("initial_target",value)}/><PricingMetricField name="counter_target" label="正常还价" suffix="%" value={text("counter_target")} onChange={(value)=>set("counter_target",value)}/><PricingMetricField name="final_target" label="最终底线" suffix="%" value={text("final_target")} onChange={(value)=>set("final_target",value)}/><PricingMetricField name="max_rounds" label="最多自动议价" suffix="轮" value={text("max_rounds")} onChange={(value)=>set("max_rounds",value)}/><PolicySelect name="below_floor_action" label="低于硬底价" value={text("below_floor_action")} onChange={(value)=>set("below_floor_action",value)}><option value="manual_review">人工确认</option><option value="reject">拒绝</option></PolicySelect></div>
      </AgentSectionCard>
      <div className="grid gap-4">
        <AgentSectionCard className="grid gap-5 xl:grid-cols-[250px_minmax(0,1fr)]">
          <div className="xl:border-r xl:border-slate-100 xl:pr-5"><div className="flex items-center gap-2"><span className="flex h-9 w-9 items-center justify-center rounded-xl bg-sky-50 text-sky-700"><Truck size={17}/></span><h2 className="font-bold">运费与包邮</h2><SectionHelp label="运费与包邮说明">卖家承担的履约成本只参与服务端硬底价；公开运费政策会进入本用户的 Runtime 策略快照。</SectionHelp></div><p className="mt-3 text-xs leading-5 text-slate-500">公开政策与必要成本联动展示；选择包邮时不再要求无关字段。</p></div>
          <div className="grid min-w-0 gap-3 md:grid-cols-2">
            <PolicySelect name="shipping_policy" label="公开运费政策" value={shippingPolicy} onChange={(value)=>set("shipping_policy",value)}><option value="unconfirmed">待人工确认</option><option value="free_shipping">包邮</option><option value="buyer_paid">买家承担运费</option><option value="seller_paid">卖家承担运费</option></PolicySelect>
            {shippingPolicy==="buyer_paid"&&<PricingMetricField name="fixed_shipping" label="对外固定运费（可留空）" suffix="元" value={text("fixed_shipping")} onChange={(value)=>set("fixed_shipping",value)}/>}
            {shippingPolicy==="seller_paid"&&<PricingMetricField name="shipping_cost" label="卖家承担成本" suffix="元" value={text("shipping_cost")} onChange={(value)=>set("shipping_cost",value)}/>}
            {shippingPolicy==="free_shipping"&&<div className="min-w-0"><span className="mb-1.5 block text-xs font-semibold text-slate-600">策略说明</span><div className="flex h-11 items-center gap-3 rounded-xl border border-emerald-200 bg-emerald-50 px-4 text-xs text-emerald-900 shadow-sm"><BadgeCheck className="shrink-0" size={17}/><span><strong>已选择包邮</strong>，无需配置承担方或运费金额。</span></div></div>}
            {shippingPolicy==="unconfirmed"&&<div className="min-w-0"><span className="mb-1.5 block text-xs font-semibold text-slate-600">策略说明</span><div className="flex h-11 items-center gap-3 rounded-xl border border-amber-200 bg-amber-50 px-4 text-xs text-amber-900 shadow-sm"><CircleDollarSign className="shrink-0" size={17}/><span>运行时将保守回复“运费需要进一步确认”。</span></div></div>}
          </div>
        </AgentSectionCard>
        <AgentSectionCard className="grid items-center gap-5 xl:grid-cols-[250px_minmax(0,1fr)]"><div className="xl:border-r xl:border-slate-100 xl:pr-5"><div className="flex items-center gap-2"><span className="flex h-9 w-9 items-center justify-center rounded-xl bg-violet-50 text-violet-700"><Truck size={17}/></span><h2 className="font-bold">发货政策</h2><SectionHelp label="发货政策说明">只有明确保存的发货时效才允许 Runtime 作为业务依据使用。</SectionHelp></div><p className="mt-3 text-xs leading-5 text-slate-500">向买家公开的承诺时效。</p></div><PolicySelect name="dispatch_policy" label="承诺时效" value={text("dispatch_policy")} onChange={(value)=>set("dispatch_policy",value)}><option value="unconfirmed">待人工确认</option><option value="same_day">当日发货</option><option value="within_24h">24 小时内发货</option><option value="within_48h">48 小时内发货</option><option value="within_72h">72 小时内发货</option></PolicySelect>
        </AgentSectionCard>
        <AgentSectionCard className="grid items-center gap-5 xl:grid-cols-[250px_minmax(0,1fr)]"><div className="xl:border-r xl:border-slate-100 xl:pr-5"><div className="flex items-center gap-2"><span className="flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-50 text-emerald-700"><BadgeCheck size={17}/></span><h2 className="font-bold">售后政策</h2><SectionHelp label="售后政策说明">保存后的公开售后规则会进入 Agent Runtime；未确认时继续保守回复。</SectionHelp></div><p className="mt-3 text-xs leading-5 text-slate-500">定义 Agent 可以公开承诺的售后范围。</p></div><PolicySelect name="after_sales_policy" label="售后范围" value={text("after_sales_policy")} onChange={(value)=>set("after_sales_policy",value)}><option value="manual_confirmation">需人工确认</option><option value="standard_support">支持标准售后</option><option value="seven_day_support">支持七天售后</option><option value="warranty_support">支持质保售后</option></PolicySelect>
        </AgentSectionCard>
        <AgentSectionCard className="grid items-center gap-5 xl:grid-cols-[250px_minmax(0,1fr)]"><div className="xl:border-r xl:border-slate-100 xl:pr-5"><div className="flex items-center gap-2"><span className="flex h-9 w-9 items-center justify-center rounded-xl bg-amber-50 text-amber-700"><Undo2 size={17}/></span><h2 className="font-bold">退货政策</h2><SectionHelp label="退货政策说明">退货承诺必须以这里保存的业务规则为依据。</SectionHelp></div><p className="mt-3 text-xs leading-5 text-slate-500">设置公开退货承诺与人工确认边界。</p></div><PolicySelect name="return_policy" label="退货范围" value={text("return_policy")} onChange={(value)=>set("return_policy",value)}><option value="manual_confirmation">需人工确认</option><option value="seven_day_no_reason">七天无理由</option><option value="quality_issue_only">仅质量问题</option><option value="not_supported">不支持退货</option></PolicySelect>
        </AgentSectionCard>
      </div>
    </AgentPageShell>
  );
}

export function AgentSafetyPage() {
  const [policy,setPolicy]=useState<SafetyPolicy|null>(null); const [message,setMessage]=useState<string|null>(null); const [saving,setSaving]=useState(false);
  useEffect(()=>{ void getSafetyPolicy().then(setPolicy).catch((cause)=>setMessage(getApiErrorMessage(cause,"安全策略加载失败"))) },[]);
  const toggle=(code:string,enabled:boolean)=>setPolicy((current)=>current?{...current,rules:current.rules.map((rule)=>rule.code===code?{...rule,enabled}:rule)}:current);
  const save=async()=>{if(!policy)return;try{setSaving(true);const next=await updateSafetyPolicy(policy.rules);setPolicy(next);setMessage(`安全策略已保存为 v${next.version}`)}catch(cause){setMessage(getApiErrorMessage(cause,"安全策略保存失败"))}finally{setSaving(false)}};
  return <AgentPageShell workspace><div className="flex h-full min-h-0 flex-col gap-4">
    <AgentPageHeader eyebrow="配置" title="安全策略" actions={<SectionHelp label="安全策略说明">Runtime、输出校验、执行事件和 Debug 使用同一个版本化规则注册表。</SectionHelp>}/>
    {message&&<p className="shrink-0 rounded-xl border border-slate-200 bg-slate-50 px-4 py-2 text-sm dark:border-slate-700 dark:bg-slate-900">{message}</p>}
    <AgentSectionCard className="flex min-h-0 flex-1 flex-col overflow-hidden p-0">
      <div className="flex shrink-0 items-center justify-between border-b border-slate-200 px-5 py-3 dark:border-slate-700">
        <div className="flex items-center gap-3"><h2 className="font-semibold">规则注册表</h2><span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs text-slate-500 dark:bg-slate-700">{policy?`${policy.registry_version} · v${policy.version}`:"加载中"}</span></div>
        <button className={agentPrimaryButtonClass} type="button" disabled={!policy||saving} onClick={()=>void save()}>{saving?<Loader2 className="animate-spin" size={16}/>:<Save size={16}/>}保存安全策略</button>
      </div>
      <div className="min-h-0 flex-1 overflow-auto">
        <table className="min-w-full text-left text-sm"><thead className="sticky top-0 z-10 bg-slate-50 text-xs text-slate-500 shadow-[0_1px_0_rgba(148,163,184,.25)] dark:bg-slate-900"><tr>{['规则名称','Rule code','作用范围','级别','类型','启用'].map((item)=><th key={item} className="px-5 py-3">{item}</th>)}</tr></thead><tbody className="divide-y divide-slate-100 dark:divide-slate-700">{policy?.rules.map((rule)=><tr className="align-top hover:bg-slate-50/70 dark:hover:bg-slate-900/50" key={rule.code}><td className="px-5 py-3"><strong>{rule.name}</strong><p className="mt-1 max-w-md text-xs leading-5 text-slate-500">{rule.description}</p></td><td className="px-5 py-3 font-mono text-xs">{rule.code}</td><td className="px-5 py-3">{rule.scope}</td><td className="px-5 py-3">{rule.severity}</td><td className="px-5 py-3">{rule.hard_rule?<span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-1 text-xs font-semibold text-emerald-800"><ShieldCheck size={14}/>硬规则</span>:<span className="rounded-full bg-sky-50 px-2 py-1 text-xs font-semibold text-sky-800">业务规则</span>}</td><td className="px-5 py-3"><input aria-label={`${rule.name}启用状态`} type="checkbox" checked={rule.enabled} disabled={rule.hard_rule} onChange={(event)=>toggle(rule.code,event.target.checked)}/></td></tr>)}</tbody></table>
      </div>
    </AgentSectionCard>
  </div></AgentPageShell>
}

type LiveChecks = {
  health: ProductCatalogHealth | null;
  categories: boolean;
  search: boolean;
  detail: boolean;
};
export function CustomerReadinessOverviewPage() {
  const navigate = useNavigate();
  const state = useConfiguration();
  const [sources, setSources] = useState<ProductSource[]>([]);
  const [recentRuns, setRecentRuns] = useState<{
    total: number;
    latestStatus: string | null;
  }>({ total: 0, latestStatus: null });
  const [policy, setPolicy] = useState<PricingPolicy | null>(null);
  const [checks, setChecks] = useState<LiveChecks>({
    health: null,
    categories: false,
    search: false,
    detail: false,
  });
  const [checking, setChecking] = useState(false);
  const verify = useCallback(async () => {
    try {
      setChecking(true);
      const [health, categories, page] = await Promise.all([
        getProductCatalogHealth(),
        getProductCatalogCategories(),
        getProductCatalogProducts({
          limit: 1,
          offset: 0,
          include_children: true,
        }),
      ]);
      const detail = page.items[0]
        ? await getProductCatalogProduct(page.items[0].product_id)
        : null;
      setChecks({
        health,
        categories: categories.items.length > 0,
        search: page.total > 0,
        detail: Boolean(detail),
      });
    } catch {
      setChecks({
        health: null,
        categories: false,
        search: false,
        detail: false,
      });
    } finally {
      setChecking(false);
    }
  }, []);
  useEffect(() => {
    void Promise.all([getProductSources(), getAgentRuns(), getPricingPolicy()])
      .then(([nextSources, nextRuns, nextPolicy]) => {
        setSources(nextSources);
        setRecentRuns({
          total: nextRuns.total,
          latestStatus: nextRuns.items[0]?.status || null,
        });
        setPolicy(nextPolicy);
      })
      .catch(() => undefined);
    void verify();
  }, [verify]);
  const activeCredential = state.credentials.find((item) => item.active);
  const activeSource = sources.find((item) => item.active);
  const toolsReady =
    PRODUCT_TOOLS.every(([name]) =>
      state.settings?.allowed_tools.includes(name),
    ) && !state.settings?.allowed_tools.includes("pricing.propose_quote");
  const ready = Boolean(
    activeCredential?.enabled &&
    activeCredential.last_test_status === "healthy" &&
    state.settings?.system_prompt.trim() &&
    activeSource?.enabled &&
    checks.health &&
    checks.categories &&
    checks.search &&
    checks.detail &&
    toolsReady &&
    state.settings.enabled === false &&
    state.settings.trigger_mode === "manual",
  );
  const items = useMemo(
    () =>
      [
        [
          "Credential",
          activeCredential?.last_test_status === "healthy",
          activeCredential
            ? `${activeCredential.name} · ${activeCredential.last_test_status}`
            : "未激活",
          "/admin/agent/model",
        ],
        [
          "业务 Prompt",
          Boolean(state.settings?.system_prompt.trim()),
          state.settings?.system_prompt.trim()
            ? `已保存 · v${state.settings.prompt_version}`
            : "为空",
          "/admin/agent/reply-policy",
        ],
        [
          "商品源",
          Boolean(activeSource?.enabled && checks.health),
          activeSource?.name || "未激活",
          "/admin/agent/product-sources",
        ],
        [
          "分类测试",
          checks.categories,
          checks.categories ? "真实分类可用" : "未通过",
          "/admin/agent/product-sources",
        ],
        [
          "搜索测试",
          checks.search,
          checks.search ? "真实搜索可用" : "未通过",
          "/admin/agent/products",
        ],
        [
          "详情测试",
          checks.detail,
          checks.detail ? "真实详情可用" : "未通过",
          "/admin/agent/products",
        ],
        [
          "商品工具授权",
          toolsReady,
          toolsReady
            ? "3/3 product.*"
            : `${state.settings?.allowed_tools.filter((name) => name.startsWith("product.")).length || 0}/3`,
          "/admin/agent/reply-policy",
        ],
        [
          "价格策略",
          Boolean(policy?.enabled),
          policy?.enabled ? "安全报价已启用" : "自动报价待业务参数确认",
          "/admin/agent/pricing",
        ],
        [
          "Debug 最近验收",
          recentRuns.latestStatus === "generated",
          recentRuns.total
            ? `${recentRuns.total} 次 Run · 最近${recentRuns.latestStatus === "generated" ? "已生成" : "未通过"}`
            : "尚无 Run",
          "/admin/agent/debug",
        ],
        [
          "自动触发状态",
          state.settings?.enabled === false &&
            state.settings.trigger_mode === "manual",
          "关闭 · manual",
          "/admin/agent/reply-policy",
        ],
      ] as const,
    [
      activeCredential,
      activeSource,
      checks,
      policy,
      recentRuns,
      state.settings,
      toolsReady,
    ],
  );
  return (
    <AgentPageShell>
      <AgentPageHeader
        eyebrow="总览"
        title="Agent 总览"
        description="当前用户的真实商品问答就绪中心；就绪不代表自动发送。"
        actions={
          <button
            type="button"
            className={agentSecondaryButtonClass}
            onClick={() => void verify()}
            disabled={checking}
          >
            <RefreshCw className={checking ? "animate-spin" : ""} size={15} />
            重新验证
          </button>
        }
      />
      <AgentSectionCard
        className={
          ready
            ? "border-emerald-300 bg-emerald-50/60 dark:border-emerald-900 dark:bg-emerald-950/20"
            : ""
        }
      >
        <div className="flex items-center gap-3">
          {ready ? (
            <CheckCircle2 className="text-emerald-600" size={28} />
          ) : (
            <AlertCircle className="text-amber-600" size={28} />
          )}
          <div>
            <h2 className="text-lg font-semibold">
              {ready ? "监督式用户问答：已就绪" : "监督式用户问答：配置中"}
            </h2>
            <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">
              商品问答与调试可独立就绪；自动报价和自动发送分别保持 fail-closed。
            </p>
          </div>
        </div>
      </AgentSectionCard>
      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-5">
        {items.map(([label, ok, detail, to]) => (
          <AgentSectionCard className="p-4" key={label}>
            <div className="flex items-center justify-between gap-2">
              <p className="text-sm font-semibold">{label}</p>
              <AgentStatusTag
                value={
                  ok
                    ? "healthy"
                    : label === "价格策略"
                      ? "disabled"
                      : "unconfigured"
                }
              />
            </div>
            <p className="mt-2 min-h-10 text-xs leading-5 text-slate-500">
              {detail}
            </p>
            <button
              type="button"
              className="mt-2 text-xs font-semibold text-emerald-700 hover:underline dark:text-emerald-300"
              onClick={() => navigate(to)}
            >
              打开配置 <ArrowRight className="inline" size={13} />
            </button>
          </AgentSectionCard>
        ))}
      </div>
    </AgentPageShell>
  );
}

export function AgentConfigRedirect() {
  const section = new URLSearchParams(useLocation().search).get("section");
  const target =
    section === "prompt"
      ? "/admin/agent/reply-policy"
      : section === "product"
        ? "/admin/agent/product-sources"
        : section === "pricing"
          ? "/admin/agent/pricing"
          : "/admin/agent/model";
  return <Navigate to={target} replace />;
}
