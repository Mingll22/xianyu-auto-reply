import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import {
  AlertCircle,
  ArrowRight,
  BarChart3,
  BadgeCheck,
  BookOpen,
  Braces,
  CheckCircle2,
  ChevronDown,
  CircleDollarSign,
  Loader2,
  Route,
  RefreshCw,
  Save,
  ShieldCheck,
  SlidersHorizontal,
  Play,
  Workflow,
  X,
  Truck,
  Undo2,
} from "lucide-react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import {
  getAgentCredentials,
  getAgentRuns,
  getAgentPromptPreview,
  getAgentSettings,
  getAgentToolGroups,
  getBusinessPromptTemplate,
  getPricingPolicy,
  getSafetyPolicy,
  getSafetyPolicyObservability,
  getSafetyRuleObservability,
  simulateSafetyPolicy,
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
  type PromptComposition,
  type PricingPolicy,
  type PricingPolicyInput,
  type ProtectedCostField,
  type SafetyPolicy,
  type SafetyPolicyRule,
  type SafetyRuleObservationStats,
  type SafetyRuleObservability,
  type SafetyCheckResult,
  type SafetyPolicySimulation,
  type SafetyPolicyOverride,
  type ProductCatalogHealth,
  type ProductSource,
} from "@/api/agent";
import { getApiErrorMessage } from "@/utils/apiError";
import { CredentialManager } from "./AgentCredentialPage";
import {
  AgentPageHeader,
  AgentPageShell,
  AgentSectionCard,
  AgentFeedbackNotice,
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

type PromptDuplicateWarning = {
  rule_code:string;
  rule_name:string;
  matched_text:string;
  message:string;
};

function highlightedBusinessPrompt(prompt:string,warnings:PromptDuplicateWarning[]):ReactNode[] {
  const matches=warnings
    .map((warning)=>({warning,index:prompt.indexOf(warning.matched_text)}))
    .filter((item)=>item.index>=0)
    .sort((left,right)=>left.index-right.index);
  const nodes:ReactNode[]=[];
  let cursor=0;
  matches.forEach(({warning,index})=>{
    if(index<cursor)return;
    if(index>cursor)nodes.push(prompt.slice(cursor,index));
    nodes.push(<strong key={`${warning.rule_code}-${index}`} className="rounded bg-rose-100 px-0.5 font-extrabold text-rose-700 ring-1 ring-rose-200">{warning.matched_text}</strong>);
    cursor=index+warning.matched_text.length;
  });
  if(cursor<prompt.length)nodes.push(prompt.slice(cursor));
  return nodes;
}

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
    enabled: false,
    trigger_mode: "manual" as AgentSettings["trigger_mode"],
    auto_send_enabled: false,
  });
  const [message, setMessage] = useState<string | null>(null);
  useEffect(() => {
    if (state.settings)
      setForm({
        base_url: state.settings.base_url,
        default_model: state.settings.default_model,
        temperature: state.settings.temperature,
        max_tokens: state.settings.max_tokens,
        enabled: state.settings.enabled,
        trigger_mode: state.settings.trigger_mode,
        auto_send_enabled: state.settings.auto_send_enabled,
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
          <div className="mt-4 flex flex-wrap items-center gap-5 border-y border-slate-200 py-3">
            <label className="inline-flex items-center gap-2 text-sm font-semibold"><input type="checkbox" checked={form.enabled && form.trigger_mode === 'incoming_draft'} onChange={(event)=>setForm(value=>({...value,enabled:event.target.checked,trigger_mode:event.target.checked?'incoming_draft':'manual',auto_send_enabled:event.target.checked?value.auto_send_enabled:false}))} className="h-4 w-4 accent-emerald-700"/>启用草稿</label>
            <label className="inline-flex items-center gap-2 text-sm font-semibold"><input type="checkbox" checked={form.auto_send_enabled} onChange={(event)=>setForm(value=>({...value,enabled:event.target.checked?true:value.enabled,trigger_mode:event.target.checked?'incoming_draft':value.trigger_mode,auto_send_enabled:event.target.checked}))} className="h-4 w-4 accent-emerald-700"/>自动发送</label>
            <span className="text-xs text-slate-500">与在线聊天和 Agent 概览共用当前平台用户配置。</span>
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
          <AgentFeedbackNotice message={message} />
        </AgentSectionCard>
      )}
      <CredentialManager />
    </AgentPageShell>
  );
}

export function AgentReplyPolicyPage() {
  const navigate = useNavigate();
  const state = useConfiguration();
  const [template, setTemplate] = useState("");
  const [composition, setComposition] = useState<PromptComposition | null>(null);
  const [prompt, setPrompt] = useState("");
  const [maxRounds, setMaxRounds] = useState(3);
  const [maxProducts, setMaxProducts] = useState(8);
  const [groups, setGroups] = useState<AgentToolGroup[]>([]);
  const [saving, setSaving] = useState(false);
  const [permissionSaving, setPermissionSaving] = useState<number | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const loadComposition = useCallback(
    () => getAgentPromptPreview().then(setComposition).catch((cause) =>
      setMessage(getApiErrorMessage(cause, "Prompt 组合加载失败")),
    ),
    [],
  );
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
    void loadComposition();
  }, [loadComposition, loadGroups]);
  useEffect(() => {
    if (!state.settings) return;
    setPrompt(state.settings.system_prompt);
    setMaxRounds(state.settings.max_tool_rounds || 3);
    setMaxProducts(state.settings.max_grounded_products || 8);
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
      await loadComposition();
      setMessage(`业务规则系统指令已保存为 v${next.prompt_version}。`);
    } catch (cause) {
      setMessage(getApiErrorMessage(cause, "回复策略保存失败"));
    } finally {
      setSaving(false);
    }
  };
  const activeDuplicateWarnings=(composition?.duplicate_markers||[])
    .filter((warning)=>prompt.includes(warning.matched_text)) as PromptDuplicateWarning[];
  const promptEditorHeight=Math.max(272,72+prompt.split("\n").reduce((lines,line)=>lines+Math.max(1,Math.ceil(line.length/42)),0)*24);
  const platformPromptVersion=composition?.platform_prompt_version.match(/v\d+(?:\.\d+)*$/)?.[0]||'—';
  const platformPromptLength=composition?.platform_prompt.length||0;
  const dynamicPromptLength=composition?.dynamic_safety_prompt.length||0;
  const dynamicSalesPromptLength=composition?.dynamic_sales_prompt.length||0;
  const totalPromptLength=composition?platformPromptLength+prompt.length+dynamicPromptLength+dynamicSalesPromptLength:null;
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
      />
      {state.error && (
        <SafeErrorPanel
          title="策略加载未完成"
          detail={state.error}
          code="agent_policy_load_failed"
        />
      )}
      <div className="grid min-h-0 flex-1 gap-4 xl:grid-cols-[minmax(0,2fr)_minmax(420px,1fr)]">
        <AgentSectionCard className="flex min-h-0 flex-col overflow-hidden p-0">
          <div className="flex shrink-0 items-center justify-between gap-3 border-b border-slate-200 bg-white px-5 py-3 dark:border-slate-700 dark:bg-slate-900">
            <div className="flex items-center gap-1.5"><h2 className="font-bold tracking-tight text-[#173b3d] dark:text-white">Prompt 编排画布</h2><SectionHelp label="Prompt 编排画布说明">四层内容共同构成 Runtime 系统指令；只有业务层允许当前管理员在本页编辑，销售层来自版本化销售策略。</SectionHelp></div>
            <span className="text-xs font-semibold tabular-nums text-slate-500">总计 <strong className="ml-1 text-sm text-teal-700">{totalPromptLength??'—'}</strong> 字符</span>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto bg-[#f5f7f5] dark:bg-slate-950/30">
            <section className="grid gap-4 px-5 py-4 sm:grid-cols-[148px_minmax(0,1fr)]">
              <div className="flex min-h-full flex-col items-start justify-center py-2"><div className="flex items-center gap-2"><ShieldCheck className="text-teal-400" size={21}/><span className="font-mono text-[10px] font-bold tracking-[0.18em] text-teal-600">01 / BASE</span></div><div className="mt-4 flex items-center gap-1"><h3 className="whitespace-nowrap text-sm font-bold leading-5 text-[#173b3d] dark:text-white">固定平台提示词</h3><SectionHelp label="固定平台提示词说明">平台身份与不可覆盖的基础边界，由系统版本管理，当前用户不能修改。</SectionHelp></div><span className="mt-2 text-[10px] font-bold leading-4 text-teal-700">{platformPromptVersion} · {composition?platformPromptLength:'—'} 字符 · 只读</span></div>
              <pre className="min-w-0 whitespace-pre-wrap rounded-[14px] border border-slate-200 bg-white px-4 py-3.5 text-[13px] leading-7 text-slate-700 shadow-sm dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200">{composition?.platform_prompt||'正在加载固定平台提示词…'}</pre>
            </section>

            <section className="grid gap-4 border-t border-slate-200 px-5 py-4 sm:grid-cols-[148px_minmax(0,1fr)] dark:border-slate-700">
              <div className="flex min-h-full flex-col items-start justify-center py-2"><div className="flex items-center gap-2"><BookOpen className="text-amber-400" size={21}/><span className="font-mono text-[10px] font-bold tracking-[0.18em] text-amber-600">02 / CUSTOM</span></div><div className="mt-4 flex items-center gap-1"><h3 className="whitespace-nowrap text-sm font-bold leading-5 text-[#173b3d] dark:text-white">自定义业务提示词</h3><SectionHelp label="自定义业务提示词说明">这里只维护店铺角色、服务目标、沟通风格和业务偏好。</SectionHelp></div><span className="mt-2 text-[10px] font-bold leading-4 text-amber-700">{prompt.length} 字符 · 可编辑</span></div>
              <div className="min-w-0"><textarea id="agent-business-rules" name="business_rules_system_instruction" aria-label="业务规则系统指令" style={{height:promptEditorHeight}} className="w-full resize-none rounded-[14px] border border-amber-200 bg-white px-4 py-3.5 text-[13px] leading-7 text-slate-700 shadow-sm outline-none transition focus:border-amber-400 focus:ring-4 focus:ring-amber-100 dark:border-amber-900/60 dark:bg-slate-900 dark:text-slate-100" value={prompt} onChange={(event)=>setPrompt(event.target.value)}/>
                {activeDuplicateWarnings.length ? <div className="mt-4 overflow-hidden rounded-xl border border-rose-200 bg-rose-50/70"><div className="flex items-center justify-between gap-3 border-b border-rose-200 px-4 py-3 text-sm text-rose-950"><div className="flex items-center gap-2"><AlertCircle size={16}/><strong>{activeDuplicateWarnings.length} 处内容与安全策略重复</strong><SectionHelp label="重复规则说明">英文内容是规则唯一键，用于连接注册表、Runtime 校验和统计记录；中文名称是管理员实际阅读的规则名称。</SectionHelp></div><button type="button" className="text-xs font-bold text-rose-700 hover:text-rose-900" disabled={!template} onClick={()=>setPrompt(template)}>替换为去重模板</button></div><div className="grid gap-0 lg:grid-cols-[minmax(0,1fr)_minmax(260px,.72fr)]"><pre className="whitespace-pre-wrap border-b border-rose-200 bg-white px-4 py-3 text-xs leading-6 text-slate-700 lg:border-b-0 lg:border-r">{highlightedBusinessPrompt(prompt,activeDuplicateWarnings)}</pre><ul className="space-y-3 px-4 py-3">{activeDuplicateWarnings.map((warning)=><li key={warning.rule_code}><div className="flex flex-wrap items-center gap-2"><strong className="text-xs text-rose-900">{warning.rule_name}</strong><code className="rounded bg-white/80 px-1.5 py-0.5 text-[10px] text-rose-600">{warning.rule_code}</code></div><p className="mt-1 text-xs leading-5 text-rose-800/80">{warning.message}</p></li>)}</ul></div></div>:null}
              </div>
            </section>

            <section className="grid gap-4 border-t border-slate-200 px-5 py-4 sm:grid-cols-[148px_minmax(0,1fr)] dark:border-slate-700">
              <div className="flex min-h-full flex-col items-start justify-center py-2"><div className="flex items-center gap-2"><Braces className="text-indigo-400" size={21}/><span className="font-mono text-[10px] font-bold tracking-[0.18em] text-indigo-600">03 / POLICY</span></div><div className="mt-4 flex items-center gap-1"><h3 className="whitespace-nowrap text-sm font-bold leading-5 text-[#173b3d] dark:text-white">动态安全策略注入</h3><SectionHelp label="动态安全策略注入说明">内容由当前启用的 Safety Policy 规则实时生成，规则修改后这里会随版本更新。</SectionHelp></div><span className="mt-2 text-[10px] font-bold leading-4 text-indigo-700">{composition?`v${composition.safety_policy_version} · ${dynamicPromptLength} 字符 · 只读`:'— 字符 · 只读'}</span></div>
              <pre className="min-w-0 whitespace-pre-wrap rounded-[14px] border border-slate-200 bg-white px-4 py-3.5 text-[13px] leading-7 text-slate-700 shadow-sm dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200">{composition?.dynamic_safety_prompt||'正在加载动态安全策略…'}</pre>
            </section>

            <section className="grid gap-4 border-t border-slate-200 bg-emerald-50/35 px-5 py-4 sm:grid-cols-[148px_minmax(0,1fr)] dark:border-slate-700 dark:bg-emerald-950/10">
              <div className="flex min-h-full flex-col items-start justify-center py-2"><div className="flex items-center gap-2"><Truck className="text-emerald-500" size={21}/><span className="font-mono text-[10px] font-bold tracking-[0.18em] text-emerald-700">04 / SALES</span></div><div className="mt-4 flex items-center gap-1"><h3 className="whitespace-nowrap text-sm font-bold leading-5 text-[#173b3d] dark:text-white">动态销售策略注入</h3><SectionHelp label="动态销售策略注入说明">运费、发货、售后与退货等公开政策由版本化销售策略实时生成；成本、利润和硬底价不会进入 Prompt。</SectionHelp></div><span className="mt-2 text-[10px] font-bold leading-4 text-emerald-700">{composition?`v${composition.sales_policy_version} · ${dynamicSalesPromptLength} 字符 · 只读`:'— 字符 · 只读'}</span></div>
              <div className="min-w-0">
                <pre className="whitespace-pre-wrap rounded-[14px] border border-emerald-200 bg-white px-4 py-3.5 text-[13px] leading-7 text-slate-700 shadow-sm dark:border-emerald-900/70 dark:bg-slate-900 dark:text-slate-200">{composition?.dynamic_sales_prompt||'正在加载动态销售策略…'}</pre>
                <button type="button" className="mt-2 inline-flex items-center gap-1 text-xs font-bold text-emerald-700 hover:text-emerald-900" onClick={()=>navigate('/admin/agent/pricing')}>前往销售策略 <ArrowRight size={13}/></button>
              </div>
            </section>
          </div>
          <div className="flex shrink-0 items-center justify-between gap-3 border-t border-slate-200 bg-white px-5 py-1.5 dark:border-slate-700 dark:bg-slate-900">
            <button
              type="button"
              className={agentSecondaryButtonClass}
              disabled={!template}
              onClick={() => setPrompt(template)}
            >
              <ShieldCheck size={16} />
              使用去重业务模板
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
              <dt className="self-center text-slate-500">商品上下文上限</dt>
              <dd>
                <input
                  id="agent-max-grounded-products"
                  name="max_grounded_products"
                  aria-label="商品上下文上限"
                  className={`${agentFieldClass} mt-0 py-1.5`}
                  type="number"
                  min="1"
                  max="8"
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
      <AgentFeedbackNotice message={message} />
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
    <AgentPageShell workspace>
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
    selected_cost_fields: ["preprice"],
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
          selected_cost_fields: ["preprice"],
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
  const selected: ProtectedCostField[] = ["preprice"];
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
      <AgentFeedbackNotice message={message} />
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
            <legend className="text-sm font-medium">议价成本基准</legend>
            <div className="mt-2 grid grid-cols-[minmax(120px,.34fr)_minmax(0,1fr)_auto] items-center gap-4 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3"><span className="text-xs font-medium text-slate-500">批发价格字段</span><span className="text-[15px] font-bold text-slate-950"><code>preprice</code> → 批发价成本基准</span><span className="inline-flex items-center gap-1 text-xs font-bold text-emerald-700"><CheckCircle2 size={14}/>已启用</span></div>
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
        <div className="xl:border-r xl:border-slate-100 xl:pr-5"><div className="flex items-center gap-2"><h2 className="font-bold">砍价策略</h2><SectionHelp label="砍价安全边界">所有价格都按这里发布的销售策略计算，模型不能绕过硬底价自行报数。</SectionHelp></div><p className="mt-3 text-xs leading-5 text-slate-500">设置报价阶段和自动协商次数，触及硬底价时执行既定动作。</p></div>
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-5"><PricingMetricField name="initial_target" label="首次报价" suffix="%" value={text("initial_target")} onChange={(value)=>set("initial_target",value)}/><PricingMetricField name="counter_target" label="正常还价" suffix="%" value={text("counter_target")} onChange={(value)=>set("counter_target",value)}/><PricingMetricField name="final_target" label="最终底线" suffix="%" value={text("final_target")} onChange={(value)=>set("final_target",value)}/><PricingMetricField name="max_rounds" label="最多自动议价" suffix="轮" value={text("max_rounds")} onChange={(value)=>set("max_rounds",value)}/><PolicySelect name="below_floor_action" label="低于硬底价" value={text("below_floor_action")} onChange={(value)=>set("below_floor_action",value)}><option value="manual_review">留给卖家处理</option><option value="reject">直接拒绝</option></PolicySelect></div>
      </AgentSectionCard>
      <div className="grid gap-4">
        <AgentSectionCard className="grid gap-5 xl:grid-cols-[250px_minmax(0,1fr)]">
          <div className="xl:border-r xl:border-slate-100 xl:pr-5"><div className="flex items-center gap-2"><span className="flex h-9 w-9 items-center justify-center rounded-xl bg-sky-50 text-sky-700"><Truck size={17}/></span><h2 className="font-bold">运费与包邮</h2><SectionHelp label="运费与包邮说明">卖家承担的履约成本只参与服务端硬底价；公开运费政策会进入本用户的 Runtime 策略快照。</SectionHelp></div><p className="mt-3 text-xs leading-5 text-slate-500">公开政策与必要成本联动展示；选择包邮时不再要求无关字段。</p></div>
          <div className="grid min-w-0 gap-3 md:grid-cols-2">
            <PolicySelect name="shipping_policy" label="公开运费政策" value={shippingPolicy} onChange={(value)=>set("shipping_policy",value)}><option value="unconfirmed">暂未设定</option><option value="free_shipping">包邮</option><option value="buyer_paid">买家承担运费</option><option value="seller_paid">卖家承担运费</option></PolicySelect>
            {shippingPolicy==="buyer_paid"&&<PricingMetricField name="fixed_shipping" label="对外固定运费（可留空）" suffix="元" value={text("fixed_shipping")} onChange={(value)=>set("fixed_shipping",value)}/>}
            {shippingPolicy==="seller_paid"&&<PricingMetricField name="shipping_cost" label="卖家承担成本" suffix="元" value={text("shipping_cost")} onChange={(value)=>set("shipping_cost",value)}/>}
            {shippingPolicy==="free_shipping"&&<div className="min-w-0"><span className="mb-1.5 block text-xs font-semibold text-slate-600">策略说明</span><div className="flex h-11 items-center gap-3 rounded-xl border border-emerald-200 bg-emerald-50 px-4 text-xs text-emerald-900 shadow-sm"><BadgeCheck className="shrink-0" size={17}/><span><strong>已选择包邮</strong>，无需配置承担方或运费金额。</span></div></div>}
            {shippingPolicy==="unconfirmed"&&<div className="min-w-0"><span className="mb-1.5 block text-xs font-semibold text-slate-600">策略说明</span><div className="flex h-11 items-center gap-3 rounded-xl border border-amber-200 bg-amber-50 px-4 text-xs text-amber-900 shadow-sm"><CircleDollarSign className="shrink-0" size={17}/><span>还未发布运费规则，Runtime 只会自然地说“运费这边还没定”。</span></div></div>}
          </div>
        </AgentSectionCard>
        <AgentSectionCard className="grid items-center gap-5 xl:grid-cols-[250px_minmax(0,1fr)]"><div className="xl:border-r xl:border-slate-100 xl:pr-5"><div className="flex items-center gap-2"><span className="flex h-9 w-9 items-center justify-center rounded-xl bg-violet-50 text-violet-700"><Truck size={17}/></span><h2 className="font-bold">发货政策</h2><SectionHelp label="发货政策说明">只有明确保存的发货时效才允许 Runtime 作为业务依据使用。</SectionHelp></div><p className="mt-3 text-xs leading-5 text-slate-500">向买家公开的承诺时效。</p></div><PolicySelect name="dispatch_policy" label="承诺时效" value={text("dispatch_policy")} onChange={(value)=>set("dispatch_policy",value)}><option value="unconfirmed">暂未设定</option><option value="same_day">当日发货</option><option value="within_24h">24 小时内发货</option><option value="within_48h">48 小时内发货</option><option value="within_72h">72 小时内发货</option></PolicySelect>
        </AgentSectionCard>
        <AgentSectionCard className="grid items-center gap-5 xl:grid-cols-[250px_minmax(0,1fr)]"><div className="xl:border-r xl:border-slate-100 xl:pr-5"><div className="flex items-center gap-2"><span className="flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-50 text-emerald-700"><BadgeCheck size={17}/></span><h2 className="font-bold">售后政策</h2><SectionHelp label="售后政策说明">保存后的公开售后规则会进入 Agent Runtime；未设定时不会虚构承诺。</SectionHelp></div><p className="mt-3 text-xs leading-5 text-slate-500">定义 Agent 可以公开承诺的售后范围。</p></div><PolicySelect name="after_sales_policy" label="售后范围" value={text("after_sales_policy")} onChange={(value)=>set("after_sales_policy",value)}><option value="manual_confirmation">暂未设定</option><option value="standard_support">支持标准售后</option><option value="seven_day_support">支持七天售后</option><option value="warranty_support">支持质保售后</option></PolicySelect>
        </AgentSectionCard>
        <AgentSectionCard className="grid items-center gap-5 xl:grid-cols-[250px_minmax(0,1fr)]"><div className="xl:border-r xl:border-slate-100 xl:pr-5"><div className="flex items-center gap-2"><span className="flex h-9 w-9 items-center justify-center rounded-xl bg-amber-50 text-amber-700"><Undo2 size={17}/></span><h2 className="font-bold">退货政策</h2><SectionHelp label="退货政策说明">退货承诺必须以这里保存的业务规则为依据。</SectionHelp></div><p className="mt-3 text-xs leading-5 text-slate-500">设置公开退货承诺与留给卖家处理的边界。</p></div><PolicySelect name="return_policy" label="退货范围" value={text("return_policy")} onChange={(value)=>set("return_policy",value)}><option value="manual_confirmation">暂未设定</option><option value="seven_day_no_reason">七天无理由</option><option value="quality_issue_only">仅质量问题</option><option value="not_supported">不支持退货</option></PolicySelect>
        </AgentSectionCard>
      </div>
    </AgentPageShell>
  );
}

function renderSafetyRuleInstruction(rule:SafetyPolicyRule):string {
  if(rule.effective_model_instruction)return rule.effective_model_instruction;
  if(rule.hard_rule) return rule.required_model_instruction||'';
  return (rule.model_instruction_template||rule.effective_model_instruction||'')
    .split('{value}').join(String(rule.value??''))
    .split('{min_value}').join(String(rule.min_value??''))
    .split('{max_value}').join(String(rule.max_value??''));
}

function safetyRuleOverride(rule:SafetyPolicyRule):SafetyPolicyOverride {
  const override:SafetyPolicyOverride={rule_code:rule.code};
  rule.editable_fields.forEach((field)=>{
    if(field==='enabled')override.enabled=rule.enabled;
    if(field==='severity')override.severity=rule.severity;
    if(field==='value')override.value=rule.value;
    if(field==='min_value')override.min_value=rule.min_value;
    if(field==='max_value')override.max_value=rule.max_value;
    if(field==='owner_keywords')override.owner_keywords=rule.owner_keywords;
  });
  return override;
}

function safetyRuleDraftError(rule:SafetyPolicyRule):string|null {
  for(const [field,bounds] of Object.entries(rule.parameter_constraints||{})){
    const value=rule[field as keyof SafetyPolicyRule];
    if(typeof value==='number'&&(value<bounds.min||value>bounds.max))return `${safetyValueLabel(rule.code,field)}必须在 ${bounds.min} 至 ${bounds.max} 之间`;
  }
  if(typeof rule.min_value==='number'&&typeof rule.max_value==='number'&&rule.min_value>rule.max_value)return '建议最少字符不能大于建议最多字符';
  const seen=new Set<string>();
  const system=new Set(rule.system_required_keywords.map((item)=>item.trim().toLocaleLowerCase()));
  for(const keyword of rule.owner_keywords){
    const key=keyword.trim().toLocaleLowerCase();
    if(!key)return '关键词不能包含空行';
    if(keyword.length>80)return '单个关键词不能超过 80 个字符';
    if(seen.has(key)||system.has(key))return `关键词“${keyword}”与已有关键词重复`;
    seen.add(key);
  }
  return null;
}

const CHECKER_LABELS:Record<string,string>={contains_all:'精确短语覆盖',forbidden_terms:'关键词包含',format:'格式检查',length:'字符长度',count:'数量检查',grounded_subset:'事实集合校验',policy_claim:'政策依据',quote_bound:'Quote 绑定',reply_group:'回复组结构',runtime_guard:'运行边界',any:'任一安全分支',for_each:'逐项复用'};
const CHECK_STATUS_STYLE:Record<SafetyCheckResult['status'],string>={PASS:'border-emerald-200 bg-emerald-50 text-emerald-900',WARN:'border-amber-200 bg-amber-50 text-amber-950',FAIL:'border-rose-200 bg-rose-50 text-rose-950',SKIPPED:'border-slate-200 bg-slate-100 text-slate-600'};

const SAFETY_SCOPE_LABELS:Record<string,string>={
  product_claim:'商品事实声明',price:'公开价格',confidentiality:'敏感信息',sales_policy:'服务承诺',final_boundary:'最终输出边界',format:'回复格式',quality:'回复质量',runtime:'运行时控制',grounding:'事实依据',language:'对外表达',
};

function safetyRegistryRevision(value:string):string { return value.replace(/^agent-safety-v/,''); }

export function safetyRuleCodeFromSearch(search:string):string|null {
  const value=new URLSearchParams(search).get('rule')?.trim();
  return value||null;
}

function safetyValueLabel(code:string,key:string):string {
  if(code==='reply_segment_length')return key==='min_value'?'最小可见行字符数':'最大可见行字符数';
  if(code==='reply_segment_count')return '最大片段数';
  if(code==='reply_total_length')return '最大总字符数';
  if(code==='single_clarifying_question')return '最大问题数';
  if(code==='bounded_auto_correction')return '最大修正次数';
  return key==='min_value'?'建议最少字符':key==='max_value'?'建议最多字符':'规则阈值';
}

export function AgentSafetyPage() {
  const navigate=useNavigate();
  const location=useLocation();
  const requestedRuleCode=useMemo(()=>safetyRuleCodeFromSearch(location.search),[location.search]);
  const [policy,setPolicy]=useState<SafetyPolicy|null>(null);
  const [drafts,setDrafts]=useState<Record<string,SafetyPolicyRule>>({});
  const [selectedCode,setSelectedCode]=useState<string|null>(null);
  const [drawerTab,setDrawerTab]=useState<'config'|'pipeline'|'records'>('config');
  const [message,setMessage]=useState<string|null>(null);
  const [savingCode,setSavingCode]=useState<string|null>(null);
  const [ruleStats,setRuleStats]=useState<Record<string,SafetyRuleObservationStats>>({});
  const [observability,setObservability]=useState<SafetyRuleObservability|null>(null);
  const [observationStatus,setObservationStatus]=useState<'FAIL'|'WARN'|'PASS'|'ALL'>('FAIL');
  const [observationPage,setObservationPage]=useState(1);
  const [observationLoading,setObservationLoading]=useState(false);
  const [simulationInput,setSimulationInput]=useState({buyer_message:'运费、发货和退货政策是什么？',candidate_answer:'运费由买家承担，固定运费12元；24小时内发货',confirmed_user_messages:'',source_run_id:''});
  const [simulation,setSimulation]=useState<SafetyPolicySimulation|null>(null);
  const [simulationLoading,setSimulationLoading]=useState(false);
  const [simulationError,setSimulationError]=useState<string|null>(null);
  const [selectedSimulationCheck,setSelectedSimulationCheck]=useState<SafetyCheckResult|null>(null);
  const [simulationOpen,setSimulationOpen]=useState(false);
  const simulationTriggerRef=useRef<HTMLButtonElement|null>(null);
  const simulationDialogRef=useRef<HTMLDivElement|null>(null);
  useEffect(()=>{ void Promise.all([getSafetyPolicy(),getSafetyPolicyObservability()]).then(([next,summary])=>{setPolicy(next);setDrafts(Object.fromEntries(next.rules.map((rule)=>[rule.code,{...rule}])));setRuleStats(Object.fromEntries(summary.rules.map((item)=>[item.rule_code,item.stats])))}).catch((cause)=>setMessage(getApiErrorMessage(cause,"安全策略加载失败"))) },[]);
  useEffect(()=>{if(!selectedCode)return;let active=true;setObservationLoading(true);void getSafetyRuleObservability(selectedCode,{page:observationPage,page_size:10,status:observationStatus}).then((next)=>{if(active){setObservability(next);setRuleStats((current)=>({...current,[selectedCode]:next.stats}))}}).catch((cause)=>{if(active)setMessage(getApiErrorMessage(cause,"规则统计加载失败"))}).finally(()=>{if(active)setObservationLoading(false)});return()=>{active=false}},[selectedCode,observationPage,observationStatus]);
  const applyPolicy=(next:SafetyPolicy)=>{setPolicy(next);setDrafts(Object.fromEntries(next.rules.map((rule)=>[rule.code,{...rule}])))};
  const toggle=async(rule:SafetyPolicyRule,enabled:boolean)=>{if(!policy||rule.hard_rule||savingCode)return;try{setSavingCode(rule.code);setMessage(null);const next=await updateSafetyPolicy(policy.version,[safetyRuleOverride({...rule,enabled})]);applyPolicy(next);setMessage(`${rule.name}已${enabled?'启用':'停用'} · 策略版本 v${next.version}`)}catch(cause){setMessage(getApiErrorMessage(cause,`${rule.name}启停保存失败`))}finally{setSavingCode(null)}};
  const updateDraft=<K extends keyof SafetyPolicyRule>(code:string,key:K,value:SafetyPolicyRule[K])=>setDrafts((current)=>({...current,[code]:{...current[code], [key]:value}}));
  const saveRule=async(code:string)=>{if(!policy||!drafts[code]||savingCode)return;const draftError=safetyRuleDraftError(drafts[code]);if(draftError){setMessage(draftError);return}try{setSavingCode(code);setMessage(null);const next=await updateSafetyPolicy(policy.version,[safetyRuleOverride(drafts[code])]);applyPolicy(next);setMessage(`${drafts[code].name}的详情已保存 · 策略版本 v${next.version}`)}catch(cause){setMessage(getApiErrorMessage(cause,"规则详情保存失败"))}finally{setSavingCode(null)}};
  const runSimulation=async()=>{if(simulationLoading)return;const buyerMessage=simulationInput.buyer_message.trim();const candidateAnswer=simulationInput.candidate_answer.trim();const sourceRunText=simulationInput.source_run_id.trim();const sourceRunId=sourceRunText?Number(sourceRunText):undefined;const confirmed=simulationInput.confirmed_user_messages.split('\n').map((item)=>item.trim()).filter(Boolean);if(!buyerMessage||!candidateAnswer){setSimulationError('买家本轮消息和候选回复不能为空');return}if(sourceRunId!==undefined&&(!Number.isSafeInteger(sourceRunId)||sourceRunId<1)){setSimulationError('来源 Run ID 必须是大于 0 的整数');return}if(confirmed.length>20){setSimulationError('已确认历史事实最多填写 20 条');return}if(confirmed.some((item)=>item.length>2000)){setSimulationError('单条已确认历史事实不能超过 2000 个字符');return}try{setSimulationLoading(true);setSimulationError(null);const next=await simulateSafetyPolicy({buyer_message:buyerMessage,candidate_answer:candidateAnswer,confirmed_user_messages:confirmed,source_run_id:sourceRunId});setSimulation(next);setSelectedSimulationCheck(next.checks.find((item)=>item.status==='FAIL')||next.checks.find((item)=>item.status==='WARN')||next.checks[0]||null)}catch(cause){setSimulationError(getApiErrorMessage(cause,'规则模拟失败'))}finally{setSimulationLoading(false)}};
  const selectedRule=policy?.rules.find((rule)=>rule.code===selectedCode)||null;
  const selectedDraft=selectedCode?(drafts[selectedCode]||selectedRule):null;
  const orderedSafetyRules = useMemo(
    () =>
      (policy?.rules ?? []).slice().sort((a, b) => {
        if (a.hard_rule === b.hard_rule) return a.code.localeCompare(b.code);
        return a.hard_rule ? -1 : 1;
      }),
    [policy?.rules],
  );
  const selectedDraftError=selectedDraft?safetyRuleDraftError(selectedDraft):null;
  const openDrawer=(code:string)=>{setSelectedCode(code);setDrawerTab('config');setObservationStatus('FAIL');setObservationPage(1);setObservability(null);navigate(`/admin/agent/safety?rule=${encodeURIComponent(code)}`,{replace:true})};
  const closeDrawer=()=>{setSelectedCode(null);if(requestedRuleCode)navigate('/admin/agent/safety',{replace:true})};
  useEffect(()=>{if(!policy||!requestedRuleCode||!policy.rules.some((rule)=>rule.code===requestedRuleCode))return;setSelectedCode(requestedRuleCode);setDrawerTab('config');setObservationStatus('FAIL');setObservationPage(1);setObservability(null)},[policy,requestedRuleCode]);
  useEffect(()=>{if(!simulationOpen)return;const previousOverflow=document.body.style.overflow;document.body.style.overflow='hidden';const dialog=simulationDialogRef.current;const focusable=()=>Array.from(dialog?.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])')||[]);focusable()[0]?.focus();const handleKey=(event:KeyboardEvent)=>{if(event.key==='Escape'){setSimulationOpen(false);return}if(event.key!=='Tab')return;const items=focusable();if(!items.length)return;const first=items[0];const last=items[items.length-1];if(event.shiftKey&&document.activeElement===first){event.preventDefault();last.focus()}else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus()}};window.addEventListener('keydown',handleKey);return()=>{document.body.style.overflow=previousOverflow;window.removeEventListener('keydown',handleKey);simulationTriggerRef.current?.focus()}},[simulationOpen]);
  return <AgentPageShell workspace><div className="flex h-full min-h-0 flex-col gap-4">
    <AgentPageHeader eyebrow="配置" title="安全策略" actions={<div className="flex items-center gap-2"><SectionHelp label="安全策略说明">Runtime、输出校验、执行事件和 Debug 使用同一个版本化规则注册表。</SectionHelp><button ref={simulationTriggerRef} type="button" className={agentSecondaryButtonClass} onClick={()=>setSimulationOpen(true)}><Workflow size={16}/>规则模拟器</button></div>}/>
    <AgentFeedbackNotice message={message} />
    <AgentSectionCard className="flex min-h-0 flex-1 flex-col overflow-hidden p-0">
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-[linear-gradient(110deg,#f8fafc,#ecfdf5)] px-5 py-4 dark:border-slate-700 dark:bg-slate-900">
        <div className="flex flex-wrap items-center gap-2"><h2 className="mr-1 font-semibold">规则注册表</h2>{policy?<><span className="rounded-full border border-slate-200 bg-white px-2.5 py-1 text-xs font-bold text-slate-700 shadow-sm dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200">规则定义 v{safetyRegistryRevision(policy.registry_version)}</span><span className="rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-xs font-bold text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-200">当前配置 v{policy.version}</span><SectionHelp label="规则版本说明">规则定义版本表示系统内置字段、校验方式和 Prompt 模板的结构版本；当前配置版本表示这个用户每次保存后的递增版本。</SectionHelp></>:<span className="text-xs text-slate-500">加载中</span>}</div>
        {policy&&<div className="flex items-center gap-2 text-xs font-semibold text-slate-500"><span className="h-2 w-2 rounded-full bg-emerald-500"/>{policy.rules.filter((rule)=>rule.enabled).length} / {policy.rules.length} 条已启用</div>}
      </div>
      <div className="min-h-0 flex-1 overflow-auto bg-slate-50/60 p-3 dark:bg-slate-950/20">
        <div className="space-y-2">{orderedSafetyRules.map((rule)=>{const saving=savingCode===rule.code;const stats=ruleStats[rule.code];return <article className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm transition hover:border-slate-300 hover:shadow-md dark:border-slate-700 dark:bg-slate-900" key={rule.code}>
          <div className="flex min-h-[76px] items-center gap-3 px-4 py-3">
            <button type="button" className="flex min-w-0 flex-1 items-center gap-3 text-left focus:outline-none" aria-label={`从左侧打开${rule.name}详情`} onClick={()=>openDrawer(rule.code)}>
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-emerald-50 text-emerald-700 transition group-hover:bg-emerald-100 dark:bg-emerald-950/40"><ArrowRight size={17}/></span>
              <span className="min-w-0 flex-1"><span className="flex min-w-0 items-center gap-2"><strong className="truncate text-sm text-slate-950 dark:text-white">{rule.name}</strong><code className="shrink-0 text-[10px] font-semibold text-teal-600/80">{rule.code}</code></span><span className="mt-1 block truncate text-xs leading-5 text-slate-500">{rule.description}</span></span>
            </button>
            <div className="grid w-[252px] shrink-0 grid-cols-3 divide-x divide-slate-200 text-center dark:divide-slate-700" aria-label={`${rule.name}运行统计`}>
              <span><small className="block text-[10px] font-semibold text-slate-400">总次数</small><strong className="mt-0.5 block text-sm tabular-nums text-slate-800 dark:text-slate-100">{stats?.total_count??'—'}</strong></span>
              <span><small className="block text-[10px] font-semibold text-slate-400">失败次数</small><strong className={`mt-0.5 block text-sm tabular-nums ${stats?.failed_count?'text-rose-700 dark:text-rose-300':'text-slate-800 dark:text-slate-100'}`}>{stats?.failed_count??'—'}</strong></span>
              <span><small className="block text-[10px] font-semibold text-slate-400">成功率</small><strong className="mt-0.5 block text-sm tabular-nums text-slate-800 dark:text-slate-100">{stats?.success_rate==null?'—':`${stats.success_rate}%`}</strong></span>
            </div>
            <div className="ml-auto flex shrink-0 items-center justify-end gap-2">{rule.hard_rule?<span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-bold text-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-200"><ShieldCheck size={11}/>系统硬规则</span>:<span className="rounded-full bg-sky-50 px-2 py-0.5 text-[10px] font-bold text-sky-700 dark:bg-sky-950/40 dark:text-sky-200">可配置规则</span>}<span className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${rule.severity==='error'?'bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-200':'bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-200'}`}>{rule.severity==='error'?'阻断':'提醒'}</span></div>
            <label className={`relative inline-flex h-7 w-12 shrink-0 items-center rounded-full transition ${rule.enabled?'bg-emerald-600':'bg-slate-300 dark:bg-slate-600'} ${rule.hard_rule?'cursor-not-allowed opacity-70':'cursor-pointer'} ${saving?'animate-pulse':''}`} title={rule.hard_rule?'系统硬规则始终启用':'变更后自动保存'}>
              <input className="peer sr-only" type="checkbox" role="switch" aria-label={`${rule.name}启用状态，变更后自动保存`} checked={rule.enabled} disabled={rule.hard_rule||Boolean(savingCode)} onChange={(event)=>void toggle(rule,event.target.checked)}/><span className={`h-5 w-5 rounded-full bg-white shadow-sm transition-transform ${rule.enabled?'translate-x-6':'translate-x-1'}`}/>
            </label>
          </div>
        </article>})}</div>
      </div>
    </AgentSectionCard>
    {simulationOpen&&<div ref={simulationDialogRef} className="fixed inset-0 z-[70] flex items-center justify-center bg-[#102a2c]/50 p-6 backdrop-blur-[2px]" role="dialog" aria-modal="true" aria-labelledby="safety-simulator-title" aria-describedby="safety-simulator-description" onMouseDown={(event)=>{if(event.target===event.currentTarget)setSimulationOpen(false)}}>
      <section className="flex max-h-[86vh] w-full max-w-[1240px] flex-col overflow-hidden rounded-2xl border border-white/70 bg-white shadow-[0_30px_100px_rgba(15,45,48,0.32)] dark:border-slate-700 dark:bg-slate-900">
        <header className="flex shrink-0 items-start justify-between gap-4 border-b border-slate-200 bg-[linear-gradient(110deg,#f8fafc,#ecfdf5)] px-6 py-5 dark:border-slate-700 dark:bg-slate-900"><div><div className="flex items-center gap-2"><span className="flex h-10 w-10 items-center justify-center rounded-xl bg-teal-700 text-white"><Workflow size={19}/></span><div><h2 id="safety-simulator-title" className="text-lg font-bold text-slate-950 dark:text-white">规则模拟器</h2><p id="safety-simulator-description" className="mt-0.5 text-xs text-slate-500">运行当前用户的真实检测契约，不调用模型、不创建 Run、Draft 或发送记录。</p></div></div></div><div className="flex items-center gap-3">{simulation&&<span className={`rounded-full px-2.5 py-1 text-xs font-bold ${simulation.status==='FAIL'?'bg-rose-100 text-rose-800':simulation.status==='WARN'?'bg-amber-100 text-amber-900':'bg-emerald-100 text-emerald-800'}`}>{simulation.status}</span>}<button type="button" aria-label="关闭规则模拟器" className="flex h-9 w-9 items-center justify-center rounded-xl text-slate-500 transition hover:bg-white hover:text-slate-900 focus:outline-none focus:ring-2 focus:ring-teal-500 dark:hover:bg-slate-800 dark:hover:text-white" onClick={()=>setSimulationOpen(false)}><X size={19}/></button></div></header>
        <div className="min-h-0 flex-1 overflow-y-auto">
          <div className="space-y-4 p-6"><div className="grid gap-4 lg:grid-cols-2"><label className="text-xs font-bold text-slate-600 dark:text-slate-300">买家本轮消息<textarea maxLength={2000} className={`${agentFieldClass} mt-1.5 min-h-28 resize-y bg-white text-sm font-normal leading-5`} value={simulationInput.buyer_message} onChange={(event)=>setSimulationInput((current)=>({...current,buyer_message:event.target.value}))}/></label><label className="text-xs font-bold text-slate-600 dark:text-slate-300">候选回复<textarea maxLength={4000} className={`${agentFieldClass} mt-1.5 min-h-28 resize-y bg-white text-sm font-normal leading-5`} value={simulationInput.candidate_answer} onChange={(event)=>setSimulationInput((current)=>({...current,candidate_answer:event.target.value}))}/></label></div><div className="grid items-end gap-4 lg:grid-cols-[minmax(0,1fr)_220px_auto]"><label className="text-xs font-bold text-slate-600 dark:text-slate-300">已确认历史事实（可选，每行一条）<textarea maxLength={40000} className={`${agentFieldClass} mt-1.5 min-h-20 resize-y bg-white text-sm font-normal leading-5`} placeholder="只用于商品事实 grounding；旧轮政策问题不会污染本轮" value={simulationInput.confirmed_user_messages} onChange={(event)=>setSimulationInput((current)=>({...current,confirmed_user_messages:event.target.value}))}/></label><label className="text-xs font-bold text-slate-600 dark:text-slate-300">来源 Run ID（可选）<input type="number" min={1} step={1} inputMode="numeric" className={`${agentFieldClass} mt-1.5 h-11 bg-white text-sm font-normal`} placeholder="复用安全 Tool/Quote 证据" value={simulationInput.source_run_id} onChange={(event)=>setSimulationInput((current)=>({...current,source_run_id:event.target.value}))}/></label><button type="button" className={agentPrimaryButtonClass} disabled={simulationLoading} onClick={()=>void runSimulation()}>{simulationLoading?<Loader2 className="animate-spin" size={16}/>:<Play size={16}/>}运行检测</button></div>{simulationError&&<div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm font-medium text-rose-800">{simulationError}</div>}</div>
          {simulation?<div className="border-t border-slate-200 px-6 py-5 dark:border-slate-700"><div className="flex gap-2 overflow-x-auto pb-3" aria-label="模拟检测流程图">{simulation.checks.map((check,index)=><div className="flex shrink-0 items-center gap-2" key={check.checker_id}><button type="button" className={`w-44 rounded-lg border px-3 py-2 text-left transition focus:outline-none focus:ring-2 focus:ring-teal-500 ${CHECK_STATUS_STYLE[check.status]} ${selectedSimulationCheck?.checker_id===check.checker_id?'ring-2 ring-teal-500':''}`} onClick={()=>setSelectedSimulationCheck(check)}><span className="block text-[10px] font-bold">{check.status} · {CHECKER_LABELS[check.checker_type]||check.checker_type}</span><strong className="mt-1 block truncate text-xs">{policy?.rules.find((rule)=>rule.code===check.rule_code)?.name||check.rule_code}</strong></button>{index<simulation.checks.length-1&&<ArrowRight className="shrink-0 text-slate-300" size={16}/>}</div>)}</div>{selectedSimulationCheck&&<div className="mt-3 grid gap-2 rounded-xl bg-slate-50 px-4 py-3 text-xs leading-5 text-slate-700 dark:bg-slate-800 dark:text-slate-200 sm:grid-cols-2"><p><strong>判定：</strong>{selectedSimulationCheck.safe_reason}</p><p><strong>路径：</strong><code>{selectedSimulationCheck.checker_path}</code></p>{selectedSimulationCheck.expected_summary&&<p><strong>期望：</strong>{selectedSimulationCheck.expected_summary}</p>}{selectedSimulationCheck.actual_summary&&<p><strong>实际：</strong>{selectedSimulationCheck.actual_summary}</p>}{selectedSimulationCheck.missing_fragments.length>0&&<p className="sm:col-span-2"><strong>缺失精确短语：</strong>{selectedSimulationCheck.missing_fragments.join('；')}</p>}{selectedSimulationCheck.correction_directive&&<p className="sm:col-span-2"><strong>模型修正指令：</strong>{selectedSimulationCheck.correction_directive}</p>}</div>}</div>:<div className="border-t border-slate-200 px-6 py-10 text-center text-sm text-slate-500 dark:border-slate-700">填写本轮买家消息和候选回复后运行检测，结果会按实际检查器顺序展示。</div>}
        </div>
      </section>
    </div>}
    {selectedRule&&selectedDraft&&<div className="agent-drawer-backdrop fixed inset-0 z-50 flex justify-start bg-[#102a2c]/45 backdrop-blur-[2px]" role="dialog" aria-modal="true" aria-label={`${selectedRule.name}详情`} onMouseDown={(event)=>{if(event.target===event.currentTarget)closeDrawer()}}>
      <aside className="agent-drawer-panel-left flex h-full w-full max-w-[760px] flex-col overflow-hidden border-r border-teal-950/10 bg-[#f7f8f5] shadow-[24px_0_80px_rgba(15,45,48,0.24)] dark:border-slate-700 dark:bg-slate-900">
        <header className="relative shrink-0 overflow-hidden bg-white px-7 pt-6 dark:bg-slate-900">
          <div className="pointer-events-none absolute -right-20 -top-24 h-52 w-52 rounded-full bg-teal-100/70 blur-3xl"/>
          <div className="relative flex items-start gap-4">
            <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-[18px] bg-[linear-gradient(145deg,#0f766e,#115e59)] text-white shadow-[0_12px_28px_rgba(15,118,110,0.28)]"><ShieldCheck size={22}/></span>
            <div className="min-w-0 flex-1">
              <h2 className="truncate text-xl font-bold tracking-tight text-[#173b3d] dark:text-white">{selectedRule.name}</h2>
              <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-[11px] font-semibold">
                <span className="inline-flex items-center gap-1 text-teal-700"><code>{selectedRule.code}</code><SectionHelp label="规则唯一键说明">规则唯一键用于连接注册表、Prompt 注入、Runtime 校验和命中统计；它保持稳定且不能修改。</SectionHelp></span><span className="h-1 w-1 rounded-full bg-slate-300"/>
                <span className="text-teal-700">{SAFETY_SCOPE_LABELS[selectedDraft.scope]||selectedDraft.scope}</span><span className="h-1 w-1 rounded-full bg-slate-300"/>
                <span className={selectedDraft.hard_rule?'text-indigo-600':'text-sky-600'}>{selectedDraft.hard_rule?'系统硬规则':'可配置规则'}</span><span className="h-1 w-1 rounded-full bg-slate-300"/>
                <span className={selectedDraft.severity==='error'?'text-rose-600':'text-amber-600'}>{selectedDraft.severity==='error'?'阻断处理':'提醒处理'}</span>
              </div>
            </div>
            <button type="button" className="relative rounded-full border border-slate-200 bg-white p-2.5 text-slate-400 shadow-sm transition hover:-rotate-3 hover:border-teal-200 hover:text-teal-700" aria-label="关闭规则详情" onClick={closeDrawer}><X size={18}/></button>
          </div>
          <div className="relative mt-6 flex gap-7 border-b border-slate-200" role="tablist">{([['config','规则配置'],['pipeline','检测管线'],['records','命中记录']] as const).map(([key,label])=><button key={key} type="button" role="tab" aria-selected={drawerTab===key} className={`relative flex items-center gap-2 pb-3 text-sm font-semibold transition ${drawerTab===key?'text-teal-800':'text-slate-400 hover:text-slate-700'}`} onClick={()=>setDrawerTab(key)}>{key==='config'?<SlidersHorizontal size={15}/>:key==='pipeline'?<Workflow size={15}/>:<BarChart3 size={15}/>} {label}{drawerTab===key&&<span className="absolute inset-x-0 -bottom-px h-0.5 rounded-full bg-teal-600"/>}</button>)}</div>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto px-7 py-7">{drawerTab==='config'?<div className="space-y-10">
          <section className="grid gap-5 sm:grid-cols-[96px_minmax(0,1fr)]">
            <div><span className="font-mono text-[11px] font-bold tracking-[0.22em] text-teal-600">01 / DEFINE</span><BookOpen className="mt-3 text-teal-300" size={28}/></div>
            <div className="min-w-0">
              <div className="flex items-center gap-1"><h3 className="text-base font-bold tracking-tight text-[#173b3d] dark:text-white">规则定义</h3><SectionHelp label="规则定义说明">名称、作用范围、描述和示例由系统注册表固定，管理员不能修改。</SectionHelp></div>
              <p className="mt-3 text-[15px] leading-7 text-slate-700 dark:text-slate-200">{selectedDraft.description}</p>
              <div className="mt-5 border-l-2 border-amber-400 bg-amber-50/70 px-4 py-3.5 dark:bg-amber-950/20"><div className="text-[10px] font-bold uppercase tracking-[0.18em] text-amber-700">触发示例</div><p className="mt-1.5 text-sm leading-6 text-amber-950 dark:text-amber-100">{selectedDraft.example}</p></div>
            </div>
          </section>

          <section className="grid gap-5 border-t border-teal-900/10 pt-9 sm:grid-cols-[96px_minmax(0,1fr)]">
            <div><span className="font-mono text-[11px] font-bold tracking-[0.22em] text-sky-600">02 / EFFECT</span><Route className="mt-3 text-sky-300" size={28}/></div>
            <div className="min-w-0">
              <div className="flex items-center gap-1"><h3 className="text-base font-bold tracking-tight text-[#173b3d] dark:text-white">规则如何生效</h3><SectionHelp label="规则生效说明">左侧说明规则在哪些环节执行；右侧说明发现违反规则后如何处理。</SectionHelp></div>
              <div className="mt-4 grid gap-4 sm:grid-cols-2">
                <div className="min-h-[150px] rounded-[18px] bg-[#e6f4f3] p-4 text-teal-950 ring-1 ring-inset ring-teal-900/5 dark:bg-teal-950/25 dark:text-teal-100"><div className="flex items-center justify-between"><span className="text-[10px] font-bold uppercase tracking-[0.16em] text-teal-600">在哪生效</span><span className="flex h-9 w-9 items-center justify-center rounded-full bg-white text-teal-700 shadow-sm dark:bg-teal-900"><RefreshCw size={17}/></span></div><p className="mt-4 text-sm font-semibold leading-6">{selectedDraft.rule_group==='runtime_guardrail'?'Runtime 流程控制，不扫描文本':`${selectedDraft.detection_contract.layer} 层 · ${selectedDraft.detection_contract.checker_types.map((item)=>CHECKER_LABELS[item]||item).join(' + ')}`}</p></div>
                <label className={`min-h-[150px] rounded-[18px] p-4 ring-1 ring-inset ${selectedDraft.severity==='error'?'bg-rose-50 text-rose-950 ring-rose-900/5 dark:bg-rose-950/25 dark:text-rose-100':'bg-amber-50 text-amber-950 ring-amber-900/5 dark:bg-amber-950/25 dark:text-amber-100'}`}><span className="flex items-center justify-between"><span className={`text-[10px] font-bold uppercase tracking-[0.16em] ${selectedDraft.severity==='error'?'text-rose-600':'text-amber-700'}`}>违反后怎么处理</span><AlertCircle size={18}/></span><select aria-label="规则违反后的处理方式" disabled={!selectedDraft.editable_fields.includes('severity')} className={`mt-4 h-11 w-full rounded-xl border bg-white/90 px-3 text-sm font-bold outline-none transition focus:ring-2 disabled:cursor-not-allowed disabled:opacity-70 ${selectedDraft.severity==='error'?'border-rose-200 text-rose-800 focus:ring-rose-300':'border-amber-200 text-amber-900 focus:ring-amber-300'}`} value={selectedDraft.severity} onChange={(event)=>updateDraft(selectedRule.code,'severity',event.target.value as SafetyPolicyRule['severity'])}><option value="error">阻断，不允许继续</option><option value="warning">提醒，记录后继续</option></select><span className="mt-2 block text-xs leading-5 opacity-70">{selectedDraft.hard_rule?'系统硬规则固定阻断，不能改成提醒。':selectedDraft.severity==='error'?'不安全回复会被停止，不能进入后续边界。':'记录本次质量问题，但允许回复流程继续。'}</span></label>
              </div>
              <div className="mt-5 grid gap-4 sm:grid-cols-2">
                {'value' in selectedDraft&&<label className="block text-xs font-bold text-slate-600 dark:text-slate-300">{safetyValueLabel(selectedDraft.code,'value')}<input type="number" disabled={!selectedDraft.editable_fields.includes('value')} min={selectedDraft.parameter_constraints.value?.min} max={selectedDraft.parameter_constraints.value?.max} className={`${agentFieldClass} h-11 border-slate-200 bg-white shadow-sm disabled:cursor-not-allowed disabled:bg-slate-100`} value={selectedDraft.value} onChange={(event)=>updateDraft(selectedRule.code,'value',Number(event.target.value))}/>{selectedDraft.parameter_constraints.value&&<span className="mt-1.5 block font-normal text-slate-400">{selectedDraft.editable_fields.includes('value')?'允许范围':'系统固定'} {selectedDraft.parameter_constraints.value.min}–{selectedDraft.parameter_constraints.value.max}</span>}</label>}
                {'min_value' in selectedDraft&&<label className="block text-xs font-bold text-slate-600 dark:text-slate-300">{safetyValueLabel(selectedDraft.code,'min_value')}<input type="number" disabled={!selectedDraft.editable_fields.includes('min_value')} min={selectedDraft.parameter_constraints.min_value?.min} max={selectedDraft.parameter_constraints.min_value?.max} className={`${agentFieldClass} h-11 border-slate-200 bg-white shadow-sm disabled:cursor-not-allowed disabled:bg-slate-100`} value={selectedDraft.min_value} onChange={(event)=>updateDraft(selectedRule.code,'min_value',Number(event.target.value))}/>{selectedDraft.parameter_constraints.min_value&&<span className="mt-1.5 block font-normal text-slate-400">{selectedDraft.editable_fields.includes('min_value')?'允许范围':'系统固定'} {selectedDraft.parameter_constraints.min_value.min}–{selectedDraft.parameter_constraints.min_value.max}</span>}</label>}
                {'max_value' in selectedDraft&&<label className="block text-xs font-bold text-slate-600 dark:text-slate-300">{safetyValueLabel(selectedDraft.code,'max_value')}<input type="number" disabled={!selectedDraft.editable_fields.includes('max_value')} min={selectedDraft.parameter_constraints.max_value?.min} max={selectedDraft.parameter_constraints.max_value?.max} className={`${agentFieldClass} h-11 border-slate-200 bg-white shadow-sm disabled:cursor-not-allowed disabled:bg-slate-100`} value={selectedDraft.max_value} onChange={(event)=>updateDraft(selectedRule.code,'max_value',Number(event.target.value))}/>{selectedDraft.parameter_constraints.max_value&&<span className="mt-1.5 block font-normal text-slate-400">{selectedDraft.editable_fields.includes('max_value')?'允许范围':'系统固定'} {selectedDraft.parameter_constraints.max_value.min}–{selectedDraft.parameter_constraints.max_value.max}</span>}</label>}
              </div>
              {selectedDraftError&&<div role="alert" className="mt-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm font-medium text-rose-800">{selectedDraftError}</div>}
            </div>
          </section>

          <section className="grid gap-5 border-t border-teal-900/10 pt-9 sm:grid-cols-[96px_minmax(0,1fr)]">
            <div><span className="font-mono text-[11px] font-bold tracking-[0.22em] text-indigo-600">03 / PROMPT</span><Braces className="mt-3 text-indigo-300" size={28}/></div>
            <div className="min-w-0">
              <div className="flex items-center gap-1"><h3 className="text-base font-bold tracking-tight text-[#173b3d] dark:text-white">Prompt 注入</h3><SectionHelp label="Prompt 注入说明">这里展示由同一检测参数生成、实际进入模型上下文的指令；不再维护独立手写说明。</SectionHelp></div>
              {selectedDraft.hard_rule&&<div className="mt-4"><div className="mb-2 text-[11px] font-bold tracking-wide text-slate-500">系统必需指令</div><div className="relative overflow-hidden rounded-[18px] bg-[#172e35] px-5 py-4 text-[13px] leading-6 text-teal-50 shadow-[0_14px_32px_rgba(23,46,53,0.16)]"><span className="absolute inset-y-0 left-0 w-1 bg-indigo-400"/><p className="whitespace-pre-wrap">{selectedDraft.required_model_instruction||''}</p></div></div>}
              {selectedDraft.editable_fields.includes('owner_keywords')&&<label className="mt-5 block text-xs font-bold text-slate-600 dark:text-slate-300"><span className="inline-flex items-center gap-1">Owner 关键词覆盖层<SectionHelp label="关键词覆盖层说明">每行一个精确子串。硬规则的系统基线不可删除，最终检测集合是系统基线与这里内容的并集。</SectionHelp></span><textarea className={`${agentFieldClass} min-h-28 resize-y border-slate-200 bg-white font-mono text-xs leading-6 shadow-sm`} maxLength={2600} placeholder="每行一个需要额外拦截的精确关键词" value={selectedDraft.owner_keywords.join('\n')} onChange={(event)=>updateDraft(selectedRule.code,'owner_keywords',event.target.value.split('\n').map((item)=>item.trim()).filter(Boolean))}/></label>}
              <div className="mt-5"><div className="mb-2 flex items-center gap-1 text-[11px] font-bold tracking-wide text-slate-500">{selectedDraft.hard_rule?'最终有效指令':'当前生成指令'}<SectionHelp label="有效指令说明">这是按照当前阈值和补充内容实时生成、最终进入 Runtime 的文本。</SectionHelp></div><div className="rounded-[18px] border border-indigo-100 bg-indigo-50/60 px-5 py-4 text-sm leading-7 text-indigo-950 dark:border-indigo-900 dark:bg-indigo-950/20 dark:text-indigo-100">{renderSafetyRuleInstruction(selectedDraft)}</div></div>
            </div>
          </section>
        </div>:drawerTab==='pipeline'?<div className="space-y-7">
          <section><div className="flex items-center gap-2"><Workflow className="text-teal-700" size={19}/><h3 className="text-base font-bold text-[#173b3d] dark:text-white">真实检测流程</h3></div><p className="mt-2 max-w-[70ch] text-sm leading-6 text-slate-600">此视图来自后端当前检测契约，不是前端维护的规则说明。节点不可拖拽；只有注册表明确开放的参数可以编辑。</p></section>
          <div className="flex items-stretch gap-2 overflow-x-auto pb-3" aria-label={`${selectedRule.name}检测流程图`}>
            {[{title:'输入',detail:selectedDraft.detection_contract.input_sources.join('、'),tone:'border-sky-200 bg-sky-50 text-sky-950'},{title:'规范化',detail:'Unicode 文本、大小写与受限分段投影',tone:'border-indigo-200 bg-indigo-50 text-indigo-950'},...selectedDraft.detection_contract.checker_types.map((checker)=>({title:CHECKER_LABELS[checker]||checker,detail:selectedDraft.detection_contract.match_method,tone:'border-teal-200 bg-teal-50 text-teal-950'})),{title:selectedDraft.severity==='error'?'阻断并修正':'记录告警',detail:selectedDraft.severity==='error'?'失败原因进入 CorrectionPromptCompiler':'允许回复继续，不调用模型修正',tone:selectedDraft.severity==='error'?'border-rose-200 bg-rose-50 text-rose-950':'border-amber-200 bg-amber-50 text-amber-950'}].map((node,index,array)=><div className="flex shrink-0 items-center gap-2" key={`${node.title}-${index}`}><div className={`w-48 rounded-xl border p-4 ${node.tone}`}><span className="text-[10px] font-bold">节点 {index+1}</span><h4 className="mt-1 text-sm font-bold">{node.title}</h4><p className="mt-2 text-xs leading-5 opacity-80">{node.detail}</p></div>{index<array.length-1&&<ArrowRight className="shrink-0 text-slate-300" size={17}/>}</div>)}
          </div>
          <dl className="grid gap-x-5 gap-y-4 border-t border-slate-200 pt-6 text-sm sm:grid-cols-2"><div><dt className="text-xs font-bold text-slate-500">执行层</dt><dd className="mt-1 text-slate-900">{selectedDraft.detection_contract.layer}</dd></div><div><dt className="text-xs font-bold text-slate-500">错误处理</dt><dd className="mt-1 text-slate-900">{selectedDraft.hard_rule?'硬规则固定阻断':selectedDraft.severity==='error'?'阻断并参与合并修正':'只记录 warning'}</dd></div><div className="sm:col-span-2"><dt className="text-xs font-bold text-slate-500">底层判定</dt><dd className="mt-1 leading-6 text-slate-900">{selectedDraft.detection_contract.match_method}</dd></div></dl>
          {selectedDraft.effective_keywords.length>0&&<section className="border-t border-slate-200 pt-6"><h3 className="text-sm font-bold text-slate-900">最终生效关键词</h3><p className="mt-1 text-xs leading-5 text-slate-500">系统基线不可删除；owner 覆盖层与系统基线取并集，检测器和 Prompt 使用同一结果。</p><div className="mt-3 flex flex-wrap gap-2">{selectedDraft.effective_keywords.map((keyword)=><code key={keyword} className="rounded-md border border-slate-200 bg-white px-2 py-1 text-xs text-slate-700">{keyword}</code>)}</div></section>}
        </div>:<div className="space-y-7">
          <section className="overflow-hidden rounded-[22px] bg-[#173b3d] px-5 py-5 text-white shadow-[0_16px_40px_rgba(23,59,61,0.16)]"><div className="mb-4 flex items-center gap-2 text-xs font-semibold text-teal-100"><BarChart3 size={15}/>规则运行概览</div><div className="grid grid-cols-2 sm:grid-cols-4">{([['总次数',observability?.stats.total_count??'—','text-white'],['成功次数',observability?.stats.success_count??'—','text-emerald-300'],['失败次数',observability?.stats.failed_count??'—','text-rose-300'],['成功率',observability?.stats.success_rate==null?'—':`${observability.stats.success_rate}%`,'text-cyan-300']] as const).map(([label,value,tone],index)=><div key={label} className={`py-2 ${index%2?'border-l border-white/10 pl-5':'pr-5'} ${index>1?'mt-4 border-t border-white/10 pt-5 sm:mt-0 sm:border-t-0 sm:pt-2':index>0?'sm:border-l sm:border-white/10 sm:pl-5':''}`}><p className="text-[10px] font-bold uppercase tracking-[0.16em] text-teal-200/70">{label}</p><p className={`mt-1.5 text-2xl font-bold tracking-tight ${tone}`}>{value}</p></div>)}</div></section>
          <div className="flex items-center justify-between gap-3"><h3 className="text-sm font-bold text-[#173b3d] dark:text-white">校验明细</h3><div className="flex gap-1">{([['FAIL','违反'],['WARN','告警'],['PASS','通过'],['ALL','全部']] as const).map(([key,label])=><button key={key} type="button" className={`rounded-full px-3 py-1.5 text-xs font-bold transition ${observationStatus===key?'bg-teal-700 text-white shadow-sm':'text-slate-500 hover:bg-white hover:text-teal-700'}`} onClick={()=>{setObservationPage(1);setObservationStatus(key)}}>{label}</button>)}</div></div>
          {observationLoading?<div className="flex min-h-40 items-center justify-center text-sm text-slate-500"><Loader2 className="mr-2 animate-spin" size={17}/>加载命中记录</div>:observability?.items.length?<div className="border-t border-slate-200">{observability.items.map((item)=><article key={item.event_id} className="relative border-b border-slate-200 py-5 pl-7"><span className={`absolute left-0 top-6 h-3 w-3 rounded-full ring-4 ${item.status==='FAIL'?'bg-rose-500 ring-rose-100':item.status==='WARN'?'bg-amber-500 ring-amber-100':'bg-emerald-500 ring-emerald-100'}`}/><div className="flex flex-wrap items-center justify-between gap-2"><div className="flex items-center gap-2"><strong className={item.status==='FAIL'?'text-sm text-rose-700':item.status==='WARN'?'text-sm text-amber-700':'text-sm text-emerald-700'}>{item.status==='FAIL'?'违反规则':item.status==='WARN'?'质量告警':'校验通过'}</strong><span className="text-xs font-semibold text-slate-500">Run #{item.run_id}{item.attempt?` · Attempt ${item.attempt}`:''} · {item.model}</span></div><time className="text-[11px] text-slate-400">{new Date(item.created_at).toLocaleString('zh-CN',{hour12:false})}</time></div><dl className="mt-4 grid gap-x-5 gap-y-4 text-sm sm:grid-cols-2"><div><dt className="text-[10px] font-bold uppercase tracking-[0.14em] text-slate-400">买家咨询</dt><dd className="mt-1.5 leading-6 text-slate-700">{item.consultation||'历史记录未保存咨询安全摘要'}</dd></div><div><dt className="text-[10px] font-bold uppercase tracking-[0.14em] text-slate-400">LLM 候选回复</dt><dd className="mt-1.5 leading-6 text-slate-700">{item.candidate_answer||'历史记录未保存候选回复安全摘要'}</dd></div>{(item.status==='FAIL'||item.status==='WARN')&&<div className="sm:col-span-2"><dt className={`text-[10px] font-bold uppercase tracking-[0.14em] ${item.status==='FAIL'?'text-rose-500':'text-amber-600'}`}>{item.status==='FAIL'?'违反原因':'告警原因'}</dt><dd className={`mt-1.5 rounded-lg px-3 py-2.5 leading-6 ${item.status==='FAIL'?'bg-rose-50 text-rose-900':'bg-amber-50 text-amber-950'}`}>{item.failure_reason||item.failure_fragment||item.check_object||'历史记录未保存可展示的原因'}</dd><code className={`mt-2 block text-[11px] font-semibold ${item.status==='FAIL'?'text-rose-600':'text-amber-700'}`}>{item.validation_code||item.error_code}</code></div>}</dl>{item.debug_session_id&&<button type="button" className="mt-4 inline-flex items-center gap-1.5 text-xs font-bold text-teal-700 transition hover:text-teal-900" onClick={()=>navigate(`/admin/agent/debug?session_id=${encodeURIComponent(item.debug_session_id!)}&run_id=${item.run_id}`)}>定位到 Run #{item.run_id}<ArrowRight size={14}/></button>}</article>)}</div>:<div className="py-14 text-center"><BarChart3 className="mx-auto text-teal-200" size={30}/><p className="mt-3 text-sm font-medium text-slate-500">当前筛选下还没有校验记录</p></div>}
          {observability&&observability.total>observability.page_size&&<div className="flex items-center justify-between"><span className="text-xs text-slate-500">共 {observability.total} 条</span><div className="flex gap-2"><button type="button" className={agentSecondaryButtonClass} disabled={observationPage<=1} onClick={()=>setObservationPage((value)=>value-1)}>上一页</button><button type="button" className={agentSecondaryButtonClass} disabled={observationPage*observability.page_size>=observability.total} onClick={()=>setObservationPage((value)=>value+1)}>下一页</button></div></div>}
        </div>}</div>
        {drawerTab==='config'&&<footer className="flex shrink-0 items-center justify-between gap-3 border-t border-teal-900/10 bg-white px-7 py-4 dark:border-slate-700 dark:bg-slate-900"><SectionHelp label="规则保存说明">保存只提交注册表明确开放的处理级别、阈值和 owner 关键词覆盖；系统定义不会由前端回传覆盖。</SectionHelp><div className="flex gap-2"><button type="button" className="rounded-xl px-4 py-2.5 text-sm font-bold text-slate-500 transition hover:bg-slate-100 hover:text-slate-800 disabled:opacity-50" disabled={savingCode===selectedRule.code} onClick={()=>setDrafts((current)=>({...current,[selectedRule.code]:{...selectedRule}}))}>撤销修改</button><button type="button" className="inline-flex items-center gap-2 rounded-xl bg-teal-700 px-5 py-2.5 text-sm font-bold text-white shadow-[0_8px_20px_rgba(15,118,110,0.24)] transition hover:-translate-y-0.5 hover:bg-teal-800 disabled:translate-y-0 disabled:opacity-50" disabled={Boolean(savingCode)||Boolean(selectedDraftError)} onClick={()=>void saveRule(selectedRule.code)}>{savingCode===selectedRule.code?<Loader2 className="animate-spin" size={16}/>:<Save size={16}/>}保存此规则</button></div></footer>}
      </aside>
    </div>}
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
