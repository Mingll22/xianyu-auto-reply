import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  Loader2,
  RefreshCw,
  Save,
  ShieldCheck,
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
    <AgentPageShell>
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
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.35fr)_390px]">
        <AgentSectionCard>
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
            className={`${agentFieldClass} mt-4 min-h-[480px] resize-y leading-6`}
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
        <div className="space-y-4">
          <AgentSectionCard>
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
          <AgentSectionCard>
            <h2 className="font-semibold">工具调用权限</h2>
            {groups.length === 0 ? (
              <p className="mt-3 text-sm text-amber-700">
                尚无已迁移的数据源工具组。
              </p>
            ) : (
              groups.map((group) => (
                <ToolGroupPermission
                  key={group.id}
                  group={group}
                  saving={permissionSaving === group.id}
                  onSave={savePermission}
                />
              ))
            )}
          </AgentSectionCard>
        </div>
      </div>
      {message && (
        <p className="text-sm text-slate-600 dark:text-slate-300">{message}</p>
      )}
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
  useEffect(() => {
    setAllowAll(group.allow_all);
    setOverrides(group.tool_overrides);
  }, [group]);
  return (
    <div className="mt-4 border-t border-slate-200 pt-4 first:border-0 first:pt-0">
      <div className="flex items-center justify-between gap-3">
        <div>
          <p className="font-semibold">{group.name}</p>
          <p className="text-xs text-slate-500">
            {group.active && group.enabled
              ? `${group.tools.length} 个服务端批准工具`
              : "工具组未激活，无法授权"}
          </p>
        </div>
        <label className="flex items-center gap-2 text-sm">
          <input
            id={`agent-tool-group-${group.id}-allow-all`}
            name={`tool_group_${group.id}_allow_all`}
            type="checkbox"
            checked={allowAll}
            disabled={!group.active || !group.enabled}
            onChange={(event) => setAllowAll(event.target.checked)}
          />
          允许此组全部工具
        </label>
      </div>
      <div className="mt-3 divide-y divide-slate-100">
        {group.tools.map((tool) => (
          <label className="flex items-start gap-2 py-2 text-sm" key={tool.id}>
            <input
              id={`agent-tool-${tool.id}-allowed`}
              name={`tool_${tool.id}_allowed`}
              className="mt-1"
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
            <span className="min-w-0">
              <span className="font-medium">{tool.display_name}</span>
              <span className="ml-2 text-xs text-slate-500">
                {tool.read_only ? "只读" : "有副作用"}
              </span>
              <code className="block break-all text-xs text-slate-500">
                {tool.stable_tool_name}
              </code>
              <span className="block text-xs text-slate-500">
                {tool.description}
              </span>
            </span>
          </label>
        ))}
      </div>
      <button
        type="button"
        className={`${agentSecondaryButtonClass} mt-3`}
        disabled={saving || !group.active || !group.enabled}
        onClick={() => onSave(group, allowAll, overrides)}
      >
        {saving ? (
          <Loader2 className="animate-spin" size={14} />
        ) : (
          <Save size={14} />
        )}
        保存工具权限
      </button>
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
    shipping_included: false,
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
          shipping_included: value.shipping_included,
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
  const complete = selected.length > 0 && ["minimum_profit_rate","target_profit_rate_min","target_profit_rate_max","min_absolute_profit","shipping_cost","initial_target","counter_target","final_target","max_rounds","quote_ttl","price_freshness"].every((key) => text(key) !== "" && Number.isFinite(Number(text(key))));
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
      shipping_cost_fen: number("shipping_cost", 100),
      shipping_included: Boolean(form.shipping_included),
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
      shipping_policy: "unconfirmed",
      shipping_bearer: "unconfirmed",
      fixed_shipping_fen: null,
      dispatch_policy: "unconfirmed",
      after_sales_policy: "manual_confirmation",
      return_policy: "manual_confirmation",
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
        actions={<SectionHelp label="销售策略说明">公开政策可进入 Agent 上下文；成本、利润、硬底价和计算过程始终只在服务端受保护边界内使用。</SectionHelp>}
      />
      {error && (
        <SafeErrorPanel
          title="价格策略加载未完成"
          detail={error}
          code="pricing_policy_load_failed"
        />
      )}
      <AgentSectionCard>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <h2 className="font-semibold">利润设置</h2>
            <SectionHelp label="价格公式说明">
              最低售价 = 成本 + max(向上取整的成本乘最低利润率, 最低绝对利润) +
              运费。各阶段目标报价不得低于最低售价。
            </SectionHelp>
            <AgentStatusTag value={policy?.enabled ? "enabled" : "disabled"} />
          </div>
          <label className="flex items-center gap-2 text-sm font-medium">
            <input
              id="agent-pricing-enabled"
              name="pricing_enabled"
              type="checkbox"
              checked={Boolean(form.enabled)}
              disabled={!complete}
              onChange={(event) => set("enabled", event.target.checked)}
            />
            启用自动报价
          </label>
        </div>
        {!complete && (
          <div className="mt-4 border-l-4 border-amber-500 bg-amber-50 px-4 py-3 text-sm text-amber-950">
            正式利润率、最低利润、运费与报价目标尚未齐全，系统保持禁用且不会输出数字报价。
          </div>
        )}
        <div className="mt-5 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          <fieldset className="md:col-span-2 xl:col-span-3">
            <legend className="text-sm font-medium">受保护成本候选字段</legend>
            <div className="mt-2 flex flex-wrap gap-2">{(["recprice","costprice","dprecprice","preprice"] as ProtectedCostField[]).map((field) => <label key={field} className="flex items-center gap-2 rounded-lg border border-slate-200 px-3 py-2 text-sm"><input type="checkbox" checked={selected.includes(field)} onChange={(event) => set("selected_cost_fields", event.target.checked ? [...selected,field] : selected.filter((item) => item !== field))}/><code>{field}</code></label>)}</div>
            <p className="mt-2 text-xs text-slate-500">聚合：max_positive（只显示字段语义，不显示任何实际成本值）</p>
          </fieldset>
          {[
            ["minimum_profit_rate", "最低利润率（%）"],
            ["target_profit_rate_min", "目标利润率下限（%）"],
            ["target_profit_rate_max", "目标利润率上限（%）"],
            ["min_absolute_profit", "最低绝对利润（元）"],
            ["shipping_cost", "运费（元）"],
          ].map(([key, label]) => (
            <label className="text-sm font-medium" key={key}>
              {label}
              <input
                id={`agent-pricing-${key}`}
                name={key}
                className={agentFieldClass}
                type="number"
                min="0"
                step={
                  key.includes("target") ||
                  key.includes("rate") ||
                  key.includes("profit") ||
                  key === "shipping_cost"
                    ? "0.01"
                    : "1"
                }
                value={text(key)}
                onChange={(event) => set(key, event.target.value)}
              />
            </label>
          ))}
        </div>
        <div className="mt-5 flex items-center gap-3">
          <button
            type="button"
            className={agentPrimaryButtonClass}
            disabled={saving || !complete}
            onClick={() => void save()}
          >
            {saving ? (
              <Loader2 className="animate-spin" size={16} />
            ) : (
              <Save size={16} />
            )}
            保存销售策略
          </button>
          <span className="text-xs text-slate-500">
            只展示公开报价结果；不展示成本或硬底价。
          </span>
        </div>
        {message && <p className="mt-3 text-sm text-slate-600">{message}</p>}
      </AgentSectionCard>
      <AgentSectionCard>
        <div className="flex items-center gap-2"><h2 className="font-semibold">砍价策略</h2><SectionHelp label="砍价安全边界">模型不能绕过硬底价；价格缺失、过期或异常一律进入人工确认。</SectionHelp></div>
        <div className="mt-4 grid gap-4 md:grid-cols-2 xl:grid-cols-5">{[["initial_target","首次报价（%）"],["counter_target","正常还价（%）"],["final_target","最终底线（%）"],["max_rounds","最多自动议价轮数"]].map(([key,label]) => <label key={key} className="text-sm font-medium">{label}<input className={agentFieldClass} type="number" value={text(key)} onChange={(event)=>set(key,event.target.value)}/></label>)}<label className="text-sm font-medium">低于硬底价<select className={agentFieldClass} value={text("below_floor_action")} onChange={(event)=>set("below_floor_action",event.target.value)}><option value="manual_review">人工确认</option><option value="reject">拒绝</option></select></label></div>
      </AgentSectionCard>
      <div className="grid gap-4 lg:grid-cols-2">
        {[['运费与包邮',['包邮：未确认','运费承担：未确认','固定运费：未设置']],['发货政策',['发货时效：未确认']],['售后政策',['售后范围：人工确认']],['退货政策',['退货政策：人工确认']]].map(([title,items]) => <AgentSectionCard key={title as string}><div className="flex items-center gap-2"><h2 className="font-semibold">{title}</h2><SectionHelp label={`${title}说明`}>未确认的业务事实不会被 Agent 承诺。</SectionHelp></div><ul className="mt-4 space-y-2 text-sm text-slate-700">{(items as string[]).map((item)=><li key={item}>{item}</li>)}</ul></AgentSectionCard>)}
      </div>
    </AgentPageShell>
  );
}

export function AgentSafetyPage() {
  const [policy,setPolicy]=useState<SafetyPolicy|null>(null); const [message,setMessage]=useState<string|null>(null);
  useEffect(()=>{ void getSafetyPolicy().then(setPolicy).catch((cause)=>setMessage(getApiErrorMessage(cause,"安全策略加载失败"))) },[]);
  const toggle=(code:string,enabled:boolean)=>setPolicy((current)=>current?{...current,rules:current.rules.map((rule)=>rule.code===code?{...rule,enabled}:rule)}:current);
  const save=async()=>{if(!policy)return;try{const next=await updateSafetyPolicy(policy.rules);setPolicy(next);setMessage(`安全策略已保存为 v${next.version}`)}catch(cause){setMessage(getApiErrorMessage(cause,"安全策略保存失败"))}};
  return <AgentPageShell><AgentPageHeader eyebrow="配置" title="安全策略" actions={<SectionHelp label="安全策略说明">Runtime、输出校验、执行事件和 Debug 使用同一个版本化规则注册表。</SectionHelp>}/>{message&&<p className="rounded-lg bg-slate-50 p-3 text-sm">{message}</p>}<AgentSectionCard><div className="flex items-center justify-between"><h2 className="font-semibold">规则注册表</h2><span className="text-xs text-slate-500">{policy?`${policy.registry_version} · v${policy.version}`:"加载中"}</span></div><div className="mt-4 overflow-x-auto"><table className="min-w-full text-left text-sm"><thead className="text-xs text-slate-500"><tr>{['规则名称','Rule code','作用范围','级别','类型','启用'].map((item)=><th key={item} className="px-3 py-2">{item}</th>)}</tr></thead><tbody className="divide-y divide-slate-100">{policy?.rules.map((rule)=><tr key={rule.code}><td className="px-3 py-3"><strong>{rule.name}</strong><p className="mt-1 max-w-md text-xs text-slate-500">{rule.description}</p></td><td className="px-3 py-3 font-mono text-xs">{rule.code}</td><td className="px-3 py-3">{rule.scope}</td><td className="px-3 py-3">{rule.severity}</td><td className="px-3 py-3">{rule.hard_rule?<span className="inline-flex items-center gap-1"><ShieldCheck size={14}/>硬规则</span>:"业务规则"}</td><td className="px-3 py-3"><input aria-label={`${rule.name}启用状态`} type="checkbox" checked={rule.enabled} disabled={rule.hard_rule} onChange={(event)=>toggle(rule.code,event.target.checked)}/></td></tr>)}</tbody></table></div><button className={`${agentPrimaryButtonClass} mt-5`} type="button" disabled={!policy} onClick={()=>void save()}><Save size={16}/>保存安全策略</button></AgentSectionCard></AgentPageShell>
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
