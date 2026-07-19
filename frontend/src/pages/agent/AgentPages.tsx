import { useCallback, useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import {
  Bot,
  Cpu,
  ChevronRight,
  FileText,
  ListTree,
  Loader2,
  RefreshCw,
  Save,
  Search,
  ShieldCheck,
  Wrench,
  X,
} from "lucide-react";
import {
  getAgentCredentials,
  getAgentMetrics,
  getAgentProviderCalls,
  getAgentRuns,
  getAgentToolCalls,
  getAgentSettings,
  getLegacyConfigSummary,
  getPricingPolicy,
  getProductSources,
  getSafetyPolicy,
  updateAgentSettings,
  type AgentCredential,
  type AgentMetrics,
  type MetricsBucket,
  type MetricsRange,
  type AgentRunLog,
  type AgentProviderCallLog,
  type AgentToolCallLog,
  type AgentSettings,
  type LegacyConfigSummary,
  type PricingPolicy,
  type ProductSource,
  type SafetyPolicy,
} from "@/api/agent";
import { useAuthStore } from "@/store/authStore";
import { getApiErrorMessage } from "@/utils/apiError";
import { CredentialManager } from "./AgentCredentialPage";
import { ProductSourceManager } from "./ProductSourceManager";
import {
  AgentPageHeader,
  AgentPagination,
  AgentPageShell,
  AgentScopeHeader,
  AgentSectionCard,
  AgentStatusTag,
  CompactEmpty,
  ReadinessIcon,
  SafeErrorPanel,
  agentFieldClass,
  agentPrimaryButtonClass,
  agentSecondaryButtonClass,
} from "./AgentPageLayout";
import { presentAgentError } from "./agentErrorPresentation";
import {
  buildPromptPolicyUpdate,
  PRODUCT_TOOL_OPTIONS,
  stableProductTools,
} from "./agentConfigPolicy";

const date = (value?: string | null) =>
  value ? new Date(value).toLocaleString() : "暂无";
const sourceLabel = (value: string) =>
  value === "debug_console" ? "调试台" : "消息触发";
const formatDuration = (value?: number | null) => value == null ? "—" : value < 1000 ? `${value} ms` : `${(value / 1000).toFixed(1)}s`;
export const formatMetricDuration = (value?: number | null) => {
  const safeValue = value ?? 0;
  return safeValue >= 1000
    ? `${(safeValue / 1000).toFixed(2)}s`
    : `${safeValue.toFixed(2)}ms`;
};
export const formatMetricRate = (value?: number | null) =>
  `${((value ?? 0) * 100).toFixed(2)}%`;
export const formatCompactCount = (value:number) => {
  const units:Array<[number,string]>=[[1_000_000_000,"B"],[1_000_000,"M"],[1_000,"K"]];
  const unit=units.find(([threshold])=>Math.abs(value)>=threshold);
  return unit?`${(value/unit[0]).toFixed(2)}${unit[1]}`:value.toFixed(2);
};
function HeaderValue({ label, value }: { label:string; value:string }) { return <span className="whitespace-nowrap"><span className="text-slate-500">{label}</span><strong className="ml-1 text-slate-900 dark:text-white">{value}</strong></span>; }
function InlineFilter({label,children,className=""}:{label:string;children:ReactNode;className?:string}) { return <label className={`group flex h-11 min-w-0 items-stretch overflow-hidden rounded-xl border border-slate-200 bg-white text-sm shadow-sm transition hover:border-slate-300 focus-within:border-sky-400 focus-within:ring-2 focus-within:ring-sky-500/10 ${className}`}><span className="flex shrink-0 items-center bg-[linear-gradient(135deg,#eff6ff,#f0fdfa)] px-3 text-[11px] font-bold tracking-wide text-sky-800">{label}</span><span aria-hidden="true" className="w-px bg-slate-200"/><span className="flex min-w-0 flex-1 items-center [&>input]:h-full [&>input]:w-full [&>input]:border-0 [&>input]:bg-transparent [&>input]:px-3 [&>input]:text-xs [&>input]:font-medium [&>input]:outline-none [&>select]:h-full [&>select]:w-full [&>select]:appearance-none [&>select]:border-0 [&>select]:bg-white [&>select]:px-3 [&>select]:text-xs [&>select]:font-semibold [&>select]:outline-none">{children}</span></label>; }
function CallStatusTag({success}:{success:boolean}) { return <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-bold ${success?'border-emerald-200 bg-emerald-50 text-emerald-800':'border-rose-200 bg-rose-50 text-rose-800'}`}><span className={`h-1.5 w-1.5 rounded-full ${success?'bg-emerald-500':'bg-rose-500'}`}/>{success?'成功':'失败'}</span> }

export function successRateColor(rate:number|null) {
  if (rate == null) return "hsl(215 16% 82%)";
  const percent=Math.max(0,Math.min(100,rate*100));
  const hue=percent<=50?percent*.36:percent<=80?18+(percent-50)*.9:45+(percent-80)*3.75;
  return `hsl(${hue} 68% 47%)`;
}

function MetricMatrix({title,kind,buckets}:{title:string;kind:'run'|'provider'|'tool';buckets:MetricsBucket[]}) {
  const rate=(bucket:MetricsBucket)=>kind==='run'?bucket.agent_success_rate:kind==='provider'?bucket.provider_success_rate:bucket.tool_success_rate;
  const count=(bucket:MetricsBucket)=>kind==='run'?bucket.agent_runs:kind==='provider'?bucket.provider_calls:bucket.tool_calls;
  const success=(bucket:MetricsBucket)=>kind==='run'?bucket.agent_success_count:kind==='provider'?bucket.provider_success_count:bucket.tool_success_count;
  const failed=(bucket:MetricsBucket)=>kind==='run'?bucket.agent_failed_count:kind==='provider'?bucket.provider_failed_count:bucket.tool_failed_count;
  const total=buckets.reduce((sum,bucket)=>sum+count(bucket),0);
  const totalSuccess=buckets.reduce((sum,bucket)=>sum+success(bucket),0);
  const totalFailed=buckets.reduce((sum,bucket)=>sum+failed(bucket),0);
  const overallRate=total?totalSuccess/total:null;
  const Icon=kind==='run'?Bot:kind==='provider'?Cpu:Wrench;
  const lastCompleted=(bucket:MetricsBucket)=>kind==='run'?bucket.agent_last_completed_at:kind==='provider'?bucket.provider_last_completed_at:bucket.tool_last_completed_at;
  const metricGroups=(bucket:MetricsBucket):Array<{label:string;items:Array<[string,string]>}>=>kind==='run'
    ? [
        {label:'调用表现',items:[['咨询数',String(bucket.agent_runs)],['成功',String(bucket.agent_success_count)],['失败',String(bucket.agent_failed_count)]]},
        {label:'耗时表现',items:[['平均耗时',formatMetricDuration(bucket.agent_average_latency_ms)],['P95 耗时',formatMetricDuration(bucket.agent_p95_latency_ms)]]},
      ]
    : kind==='provider'
      ? [
          {label:'调用表现',items:[['调用数',String(bucket.provider_calls)],['成功',String(bucket.provider_success_count)],['失败',String(bucket.provider_failed_count)]]},
          {label:'耗时表现',items:[['平均耗时',formatMetricDuration(bucket.provider_average_latency_ms)],['P95 耗时',formatMetricDuration(bucket.provider_p95_latency_ms)]]},
          {label:'Token 使用',items:[['输入',formatCompactCount(bucket.prompt_tokens)],['输出',formatCompactCount(bucket.completion_tokens)],['缓存率',bucket.cache_rate==null?'—':`${(bucket.cache_rate*100).toFixed(2)}%`]]},
        ]
      : [
          {label:'调用表现',items:[['调用数',String(bucket.tool_calls)],['成功',String(bucket.tool_success_count)],['失败',String(bucket.tool_failed_count)],['结果数',String(bucket.tool_result_count)]]},
          {label:'耗时表现',items:[['平均耗时',formatMetricDuration(bucket.tool_average_latency_ms)],['P95 耗时',formatMetricDuration(bucket.tool_p95_latency_ms)]]},
        ];
  return <div className="grid min-w-0 gap-4 border-t border-slate-200/80 py-4 first:border-t-0 first:pt-0 last:pb-0 lg:grid-cols-[190px_minmax(0,1fr)] dark:border-slate-700">
    <div className="grid min-h-[82px] grid-cols-2 grid-rows-2 border-r border-slate-100 pr-4 dark:border-slate-700">
      <span className={`flex h-10 w-10 items-center justify-center self-start rounded-xl ${kind==='run'?'bg-emerald-100 text-emerald-700':kind==='provider'?'bg-sky-100 text-sky-700':'bg-violet-100 text-violet-700'}`}><Icon size={19}/></span>
      <h3 className="self-start justify-self-end rounded-full bg-slate-100 px-2.5 py-1 text-xs font-black tracking-[.16em] text-slate-700 dark:bg-slate-700 dark:text-slate-100">{title}</h3>
      <strong className="self-end text-2xl font-black tabular-nums tracking-tight text-slate-950 dark:text-white">{overallRate==null?'—':`${(overallRate*100).toFixed(1)}%`}</strong>
      <div className="self-end justify-self-end text-right text-[10px] font-semibold leading-4 text-slate-500"><span className="block">总次数 <b className="text-slate-800 dark:text-slate-100">{total}</b></span><span className="block">失败 <b className="text-rose-600">{totalFailed}</b></span></div>
    </div>
    <div className="min-w-0 self-center"><div className="mb-2 flex items-center justify-between text-[10px] font-medium text-slate-400"><span>较早</span><span>{buckets.length} 个统计时段</span><span>最近</span></div><div className="grid h-11 items-stretch gap-1 rounded-xl border border-slate-100 bg-[linear-gradient(180deg,rgba(248,250,252,.5),rgba(241,245,249,.9))] p-1.5 dark:border-slate-700 dark:bg-slate-950/30" style={{gridTemplateColumns:`repeat(${Math.max(1,buckets.length)},minmax(0,1fr))`}}>{buckets.map((bucket,index)=>{const successRate=rate(bucket);const groups=metricGroups(bucket);const edge=index<2?'left-0':index>buckets.length-3?'right-0':'left-1/2 -translate-x-1/2';const time=`${new Date(bucket.start_at).toLocaleString()}${bucket.end_at?` — ${new Date(bucket.end_at).toLocaleString()}`:''}`;const recent=lastCompleted(bucket);const label=`${title} 第 ${index+1} 个时段，成功率 ${successRate==null?'暂无数据':`${(successRate*100).toFixed(1)}%`}，最近调用 ${date(recent)}`;const color=successRateColor(successRate);return <button key={bucket.start_at} type="button" aria-label={label} className="group relative h-full rounded-md border border-white/70 outline-none ring-offset-2 transition hover:z-20 hover:-translate-y-0.5 hover:shadow-md focus-visible:z-20 focus-visible:ring-2 focus-visible:ring-emerald-500" style={{background:`radial-gradient(circle at 28% 20%,rgba(255,255,255,.82),transparent 38%),linear-gradient(145deg,color-mix(in srgb,${color} 58%,white),${color})`,boxShadow:'inset 0 1px 0 rgba(255,255,255,.7),inset 0 -7px 13px rgba(15,23,42,.08)',opacity:count(bucket)?1:.48}}><span role="tooltip" className={`pointer-events-none absolute bottom-full ${edge} mb-3 hidden w-[320px] overflow-hidden rounded-2xl border border-slate-200 bg-white text-left text-slate-900 shadow-[0_18px_50px_rgba(15,23,42,.18)] group-hover:block group-focus-visible:block dark:border-slate-600 dark:bg-slate-800 dark:text-white`}><span className="block h-1" style={{background:`linear-gradient(90deg,color-mix(in srgb,${color} 45%,white),${color})`}}/><span className="block border-b border-slate-100 px-4 py-3 dark:border-slate-700"><span className="flex items-center justify-between gap-3"><strong className="text-sm">{title}</strong><span className="rounded-full bg-slate-100 px-2.5 py-1 text-[11px] font-bold text-slate-700 dark:bg-slate-700 dark:text-slate-100">{successRate==null?'暂无数据':`${(successRate*100).toFixed(1)}%`}</span></span><span className="mt-1.5 block text-[10px] leading-4 text-slate-500 dark:text-slate-300">{time}</span><span className="mt-1 flex items-center justify-between gap-4 text-[10px] font-semibold text-slate-600 dark:text-slate-200"><span>最近调用</span><strong className="whitespace-nowrap text-right tabular-nums">{date(recent)}</strong></span></span><span className="block space-y-3 px-4 py-3.5">{groups.map((group)=><span className="block" key={group.label}><span className="mb-1.5 block text-[9px] font-black uppercase tracking-[.14em] text-slate-400">{group.label}</span><span className="grid grid-cols-2 gap-2">{group.items.map(([key,value])=><span className="flex items-center justify-between gap-3 rounded-lg bg-slate-50 px-2.5 py-2 dark:bg-slate-700/70" key={key}><span className="text-[10px] font-medium text-slate-500 dark:text-slate-300">{key}</span><strong className="whitespace-nowrap text-right text-xs font-bold tabular-nums text-slate-800 dark:text-slate-100">{value}</strong></span>)}</span></span>)}</span></span></button>})}</div></div>
  </div>
}

function useAgentDashboard() {
  const [settings, setSettings] = useState<AgentSettings | null>(null);
  const [credentials, setCredentials] = useState<AgentCredential[]>([]);
  const [metrics, setMetrics] = useState<AgentMetrics | null>(null);
  const [productSources, setProductSources] = useState<ProductSource[]>([]);
  const [pricingPolicy, setPricingPolicy] = useState<PricingPolicy | null>(null);
  const [safetyPolicy, setSafetyPolicy] = useState<SafetyPolicy | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const initialLoad = useRef(false);
  const load = useCallback(async () => {
    try {
      setLoading(true);
      const [nextSettings, nextCredentials, nextMetrics, nextSources, nextPricingPolicy, nextSafetyPolicy] = await Promise.all([
        getAgentSettings(),
        getAgentCredentials(),
        getAgentMetrics("24h"),
        getProductSources(),
        getPricingPolicy(),
        getSafetyPolicy(),
      ]);
      setSettings(nextSettings);
      setCredentials(nextCredentials);
      setMetrics(nextMetrics);
      setProductSources(nextSources);
      setPricingPolicy(nextPricingPolicy);
      setSafetyPolicy(nextSafetyPolicy);
      setError(null);
    } catch (cause) {
      setError(getApiErrorMessage(cause, "无法读取当前用户的 Agent 配置。"));
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => {
    if (initialLoad.current) return;
    initialLoad.current = true;
    void load();
  }, [load]);
  return { settings, credentials, metrics, productSources, pricingPolicy, safetyPolicy, error, loading, load };
}

export function AgentOverviewPage() {
  const navigate = useNavigate();
  const { user } = useAuthStore();
  const { settings, credentials, metrics, productSources, pricingPolicy, safetyPolicy, error, loading, load } =
    useAgentDashboard();
  const active = credentials.find((item) => item.active);
  const activeSource = productSources.find((item) => item.active);
  const [metricRange,setMetricRange]=useState<MetricsRange>('24h');
  const [matrixMetrics,setMatrixMetrics]=useState<AgentMetrics|null>(null);
  useEffect(()=>{if(metrics&&metricRange==='24h')setMatrixMetrics(metrics)},[metrics,metricRange]);
  const changeRange=async(next:MetricsRange)=>{setMetricRange(next);setMatrixMetrics(await getAgentMetrics(next))};
  const readiness = [
    {
      title: "模型与凭据",
      description: active
        ? `当前生效：${active.name}`
        : "添加、测试并激活当前用户 Credential。",
      state: active?.last_test_status === "failed" || active?.last_test_status === "unavailable" ? "error" : active ? "ready" : "missing",
      to: "/admin/agent/model",
    },
    {
      title: "回复策略",
      description: settings?.system_prompt?.trim()
        ? "业务 Prompt 已保存。"
        : "补充客服语气、边界与追问策略。",
      state: settings?.system_prompt?.trim() ? "ready" : "missing",
      to: "/admin/agent/reply-policy",
    },
    {
      title: "安全策略",
      description: safetyPolicy?.rules.length
        ? `${safetyPolicy.rules.length} 条服务端安全规则已生效。`
        : "加载并确认当前用户的安全规则。",
      state: safetyPolicy?.rules.length ? "ready" : "missing",
      to: "/admin/agent/safety",
    },
    {
      title: "商品数据源",
      description: activeSource
        ? `当前生效：${activeSource.name} · v${activeSource.version}`
        : "新增、测试并激活当前用户的商品数据源。",
      state: activeSource?.last_test_status === "failed" ? "error" : activeSource?.enabled ? "ready" : "missing",
      to: "/admin/agent/product-sources",
    },
    {
      title: "销售策略",
      description: pricingPolicy
        ? `策略 v${pricingPolicy.version} 已保存${pricingPolicy.enabled ? "，自动报价已启用" : "，自动报价未启用"}。`
        : "配置公开履约政策与受保护报价规则。",
      state: pricingPolicy ? "ready" : "missing",
      to: "/admin/agent/pricing",
    },
    {
      title: "Agent 调试",
      description: metrics?.agent_runs
        ? `已有 ${metrics.agent_runs} 次历史 Run。`
        : "使用隔离调试会话验证配置，不会发送消息。",
      state: metrics?.agent_runs ? "ready" : "missing",
      to: "/admin/agent/debug",
    },
  ] as const;
  const summary = [
    {
      label: "Agent Runs",
      value: String(metrics?.agent_runs ?? 0),
      tone: "emerald",
      details: [
        ["成功率", formatMetricRate(metrics?.agent_success_rate)],
        ["平均耗时", formatMetricDuration(metrics?.agent_average_latency_ms)],
        ["P95 耗时", formatMetricDuration(metrics?.agent_p95_latency_ms)],
        ["最近调用", date(metrics?.agent_last_completed_at)],
      ],
    },
    {
      label: "Provider Calls",
      value: String(metrics?.provider_calls ?? 0),
      tone: "sky",
      details: [
        ["成功率", formatMetricRate(metrics?.provider_success_rate)],
        ["平均耗时", formatMetricDuration(metrics?.provider_average_latency_ms)],
        ["P95 耗时", formatMetricDuration(metrics?.provider_p95_latency_ms)],
        ["最近调用", date(metrics?.provider_last_completed_at)],
      ],
    },
    {
      label: "Tool Calls",
      value: String(metrics?.tool_calls ?? 0),
      tone: "violet",
      details: [
        ["成功率", formatMetricRate(metrics?.tool_success_rate)],
        ["平均耗时", formatMetricDuration(metrics?.tool_average_latency_ms)],
        ["P95 耗时", formatMetricDuration(metrics?.tool_p95_latency_ms)],
        ["最近调用", date(metrics?.tool_last_completed_at)],
      ],
    },
    {
      label: "Token",
      value: formatCompactCount(metrics?.total_tokens ?? 0),
      tone: "amber",
      details: [
        ["输入", formatCompactCount(metrics?.prompt_tokens ?? 0)],
        ["输出", formatCompactCount(metrics?.completion_tokens ?? 0)],
        ["缓存", formatCompactCount(metrics?.cached_prompt_tokens ?? 0)],
        ["缓存率", formatMetricRate(metrics?.cache_rate)],
      ],
    },
  ] as const;
  return (
    <AgentPageShell>
      <AgentPageHeader
        eyebrow="Agent 控制台"
        title="Agent 概览"
        actions={
          <button
            type="button"
            className={agentSecondaryButtonClass}
            onClick={() => void load()}
            disabled={loading}
          >
            <RefreshCw size={15} />
            刷新状态
          </button>
        }
      />
      <AgentScopeHeader
        settings={settings}
        credentials={credentials}
        metrics={metrics}
        username={user?.username}
      />
      {error && (
        <SafeErrorPanel
          title="概览加载未完成"
          detail={error}
          code="agent_overview_load_failed"
        />
      )}
      <section className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        {[
          ["Agent", settings?.enabled ? "已启用" : "已停用"],
          [
            "触发方式",
            settings?.trigger_mode === "incoming_draft"
              ? "生成草稿"
              : "手动生成",
          ],
          ["自动发送", settings?.auto_send_enabled ? "已启用" : "已关闭"],
          ["当前 Credential", active?.name || "未激活"],
          [
            "商品数据源",
            activeSource?.last_test_status || (activeSource ? "unknown" : "unconfigured"),
          ],
          ["最近成功", date(metrics?.last_success_at)],
          ["最近失败", date(metrics?.last_error_at)],
        ].map(([label, value]) => (
          <AgentSectionCard className="grid min-w-0 grid-cols-[minmax(100px,.42fr)_minmax(0,1fr)] items-baseline gap-4 p-4" key={label}>
            <p className="text-xs font-medium text-slate-500 dark:text-slate-300">
              {label}
            </p>
            <p className="truncate text-right text-[15px] font-bold text-slate-950 dark:text-white">
              {label === "商品数据源" ? <AgentStatusTag value={value} /> : value}
            </p>
          </AgentSectionCard>
        ))}
      </section>
      <div className="grid items-stretch gap-4 xl:grid-cols-[minmax(0,1fr)_350px]">
        <AgentSectionCard className="min-w-0 overflow-visible border-emerald-100 bg-[radial-gradient(circle_at_top_right,rgba(186,230,253,.34),transparent_32%),linear-gradient(145deg,rgba(236,253,245,.75),rgba(248,250,252,.95)_48%)] dark:border-slate-700 dark:bg-slate-900">
          <div className="flex flex-wrap items-center justify-between gap-4"><div className="flex items-center gap-2"><span className="h-2.5 w-2.5 rounded-full bg-emerald-500 shadow-[0_0_0_5px_rgba(16,185,129,.12)]"/><h2 className="font-bold text-slate-950 dark:text-white">业务健康矩阵</h2></div><div className="flex items-center gap-3"><span className="hidden items-center gap-2 text-[10px] font-medium text-slate-500 sm:flex"><i className="h-2 w-2 rounded-full bg-rose-500"/>异常<i className="ml-1 h-2 w-2 rounded-full bg-amber-500"/>波动<i className="ml-1 h-2 w-2 rounded-full bg-emerald-500"/>健康</span><div className="inline-flex rounded-xl border border-white bg-white/80 p-1 shadow-sm ring-1 ring-slate-200/70 dark:border-slate-700 dark:bg-slate-800">{(['24h','7d','30d'] as MetricsRange[]).map((range)=><button type="button" key={range} className={`rounded-lg px-3 py-1.5 text-xs font-bold transition ${metricRange===range?'bg-emerald-600 text-white shadow-sm':'text-slate-500 hover:bg-emerald-50 hover:text-emerald-800 dark:text-slate-300 dark:hover:bg-slate-700'}`} onClick={()=>void changeRange(range)}>{range==='24h'?'1 天':range==='7d'?'7 天':'30 天'}</button>)}</div></div></div>
          <div className="mt-4 grid gap-3"><MetricMatrix title="咨询" kind="run" buckets={matrixMetrics?.buckets||[]}/><MetricMatrix title="模型" kind="provider" buckets={matrixMetrics?.buckets||[]}/><MetricMatrix title="工具" kind="tool" buckets={matrixMetrics?.buckets||[]}/></div>
        </AgentSectionCard>
        <AgentSectionCard className="flex flex-col">
          <div className="flex items-center justify-between gap-3"><h2 className="font-semibold text-slate-950 dark:text-white">配置完整度</h2><span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-semibold text-slate-600 dark:bg-slate-700 dark:text-slate-200">{readiness.filter((item) => item.state === "ready").length}/{readiness.length}</span></div>
          <div className="mt-3 flex-1 divide-y divide-slate-100 dark:divide-slate-700">{readiness.map((item,index)=><button type="button" className="group flex w-full items-center gap-2.5 py-3 text-left" key={item.title} title={item.description} onClick={()=>navigate(item.to)}><ReadinessIcon state={item.state}/><span className="w-4 text-[11px] font-semibold text-slate-400">{index+1}</span><span className="min-w-0 flex-1 truncate text-sm font-medium text-slate-900 dark:text-white">{item.title}</span><ChevronRight className="shrink-0 text-slate-300 transition group-hover:translate-x-0.5 group-hover:text-emerald-600" size={15}/></button>)}</div>
          <p className="mt-3 text-xs leading-5 text-slate-500">所有设置只作用于当前平台用户。</p>
        </AgentSectionCard>
      </div>
      <AgentSectionCard>
        <div className="flex items-center justify-between gap-3">
          <div>
            <h2 className="font-semibold text-slate-950 dark:text-white">
              运行摘要 · 最近 24 小时
            </h2>
          </div>
          <button
            type="button"
            className="text-sm font-semibold text-emerald-700 hover:underline dark:text-emerald-300"
            onClick={() => navigate("/admin/agent/runs")}
          >
            查看运行记录
          </button>
        </div>
        {metrics ? (
          <div className="mt-4 grid gap-4 md:grid-cols-2 xl:grid-cols-4">
            {summary.map((card) => (
              <div
                className={`relative overflow-hidden rounded-2xl border p-5 shadow-sm ${card.tone === "emerald" ? "border-emerald-100 bg-emerald-50/60" : card.tone === "sky" ? "border-sky-100 bg-sky-50/60" : card.tone === "violet" ? "border-violet-100 bg-violet-50/60" : "border-amber-100 bg-amber-50/60"} dark:border-slate-700 dark:bg-slate-950/35`}
                key={card.label}
              >
                <span className={`absolute inset-x-0 top-0 h-1 ${card.tone === "emerald" ? "bg-emerald-500" : card.tone === "sky" ? "bg-sky-500" : card.tone === "violet" ? "bg-violet-500" : "bg-amber-500"}`} />
                <p className="text-xs font-bold uppercase tracking-[.12em] text-slate-500 dark:text-slate-300">
                  {card.label}
                </p>
                <p className="mt-2 text-3xl font-black tabular-nums tracking-tight text-slate-950 dark:text-white">
                  {card.value}
                </p>
                <dl className="mt-5 grid gap-2">
                  {card.details.map(([label, value]) => (
                    <div className="grid min-w-0 grid-cols-[minmax(72px,.62fr)_minmax(0,1fr)] items-baseline gap-3 rounded-lg bg-white/75 px-3 py-2.5 dark:bg-slate-900/70" key={label}>
                      <dt className="text-[11px] font-medium text-slate-500 dark:text-slate-300">{label}</dt>
                      <dd className="truncate text-right text-[14px] font-bold tabular-nums text-slate-950 dark:text-white">{value}</dd>
                    </div>
                  ))}
                </dl>
              </div>
            ))}
          </div>
        ) : (
          <div className="mt-4">
            <CompactEmpty
              title="暂无历史运行数据"
              description="不会用空图表占位；完成配置后，在隔离调试台查看真实 Run。"
              action={
                <button
                  type="button"
                  className={agentSecondaryButtonClass}
                  onClick={() => navigate("/admin/agent/debug")}
                >
                  <Bot size={16} />
                  打开 Debug
                </button>
              }
            />
          </div>
        )}
      </AgentSectionCard>
    </AgentPageShell>
  );
}

type ConfigSection =
  "credentials" | "prompt" | "product" | "pricing" | "legacy";
const configSections: Array<[ConfigSection, string, string]> = [
  ["credentials", "模型与凭据", "Provider、模型与当前用户 Credential"],
  ["prompt", "提示词与策略", "业务 Prompt、触发与工具边界"],
  ["product", "商品服务", "用户级 Product Intelligence 配置"],
  ["pricing", "价格策略", "硬底价、报价与安全校验"],
  ["legacy", "旧配置迁移", "仅安全预览，默认不执行认领"],
];

function ModelSettings({
  settings,
  onSaved,
}: {
  settings: AgentSettings;
  onSaved: (next: AgentSettings) => void;
}) {
  const [values, setValues] = useState(() => ({
    base_url: settings.base_url,
    default_model: settings.default_model,
    temperature: settings.temperature,
    max_tokens: settings.max_tokens,
    enabled: settings.enabled,
  }));
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  useEffect(
    () =>
      setValues({
        base_url: settings.base_url,
        default_model: settings.default_model,
        temperature: settings.temperature,
        max_tokens: settings.max_tokens,
        enabled: settings.enabled,
      }),
    [settings],
  );
  const save = async () => {
    try {
      setSaving(true);
      onSaved(await updateAgentSettings(values));
      setMessage("模型设置已保存到当前平台用户。");
    } catch (cause) {
      setMessage(getApiErrorMessage(cause, "模型设置保存失败"));
    } finally {
      setSaving(false);
    }
  };
  return (
    <AgentSectionCard>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="font-semibold text-slate-950 dark:text-white">
            模型运行设置
          </h2>
          <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">
            只影响当前平台用户；默认保持手动生成与停用状态。
          </p>
        </div>
        <label className="flex items-center gap-2 text-sm font-medium">
          <input
            type="checkbox"
            checked={values.enabled}
            onChange={(event) =>
              setValues((current) => ({
                ...current,
                enabled: event.target.checked,
              }))
            }
          />
          启用 Agent
        </label>
      </div>
      <div className="mt-4 grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <label className="text-sm font-medium">
          Provider Base URL
          <input
            className={agentFieldClass}
            value={values.base_url}
            onChange={(event) =>
              setValues((current) => ({
                ...current,
                base_url: event.target.value,
              }))
            }
          />
        </label>
        <label className="text-sm font-medium">
          默认模型
          <input
            className={agentFieldClass}
            value={values.default_model}
            onChange={(event) =>
              setValues((current) => ({
                ...current,
                default_model: event.target.value,
              }))
            }
          />
        </label>
        <label className="text-sm font-medium">
          temperature
          <input
            className={agentFieldClass}
            type="number"
            min="0"
            max="2"
            step="0.1"
            value={values.temperature}
            onChange={(event) =>
              setValues((current) => ({
                ...current,
                temperature: Number(event.target.value),
              }))
            }
          />
        </label>
        <label className="text-sm font-medium">
          max tokens
          <input
            className={agentFieldClass}
            type="number"
            min="1"
            value={values.max_tokens}
            onChange={(event) =>
              setValues((current) => ({
                ...current,
                max_tokens: Number(event.target.value),
              }))
            }
          />
        </label>
      </div>
      <div className="mt-4 flex items-center gap-3">
        <button
          type="button"
          className={agentPrimaryButtonClass}
          onClick={() => void save()}
          disabled={saving}
        >
          {saving ? (
            <Loader2 className="animate-spin" size={16} />
          ) : (
            <Save size={16} />
          )}
          保存模型设置
        </button>
        {message && (
          <p className="text-sm text-slate-600 dark:text-slate-300">
            {message}
          </p>
        )}
      </div>
    </AgentSectionCard>
  );
}

function PromptPolicyEditor({
  settings,
  onSaved,
}: {
  settings: AgentSettings;
  onSaved: (next: AgentSettings) => void;
}) {
  const [values, setValues] = useState(() => ({
    system_prompt: settings.system_prompt,
    trigger_mode: settings.trigger_mode,
    max_tool_rounds: settings.max_tool_rounds,
    max_grounded_products: settings.max_grounded_products,
    allowed_tools: stableProductTools(settings.allowed_tools),
  }));
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [drawer, setDrawer] = useState<"platform" | "effective" | null>(null);
  useEffect(() => {
    setValues({
      system_prompt: settings.system_prompt,
      trigger_mode: settings.trigger_mode,
      max_tool_rounds: settings.max_tool_rounds,
      max_grounded_products: settings.max_grounded_products,
      allowed_tools: stableProductTools(settings.allowed_tools),
    });
    setDirty(false);
  }, [settings]);
  const update = (next: Partial<typeof values>) => {
    setValues((current) => ({ ...current, ...next }));
    setDirty(true);
  };
  const save = async () => {
    try {
      setSaving(true);
      onSaved(await updateAgentSettings(buildPromptPolicyUpdate(values)));
      setDirty(false);
    } finally {
      setSaving(false);
    }
  };
  const tools = PRODUCT_TOOL_OPTIONS;
  return (
    <>
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.3fr)_360px]">
        <AgentSectionCard>
          <div className="flex items-start justify-between gap-3">
            <div>
              <h2 className="font-semibold text-slate-950 dark:text-white">
                业务 Prompt
              </h2>
              <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">
                定义客服语气、业务范围与人工确认要求；平台安全规则始终由服务端附加。
              </p>
            </div>
            <span className="shrink-0 text-xs font-semibold text-slate-500 dark:text-slate-300">
              {values.system_prompt.length} 字符{" "}
              {dirty ? "· 未保存" : "· 已保存"}
            </span>
          </div>
          <textarea
            className={`${agentFieldClass} mt-4 min-h-64 resize-y leading-6`}
            value={values.system_prompt}
            onChange={(event) => update({ system_prompt: event.target.value })}
            placeholder="输入当前用户的业务提示词…"
          />
          <div className="mt-3 flex flex-wrap gap-2">
            <button
              type="button"
              className={agentSecondaryButtonClass}
              onClick={() =>
                update({
                  system_prompt:
                    "你是客服助理。先确认商品依据；按商品工具事实回答库存，按有效报价回答价格；信息不足时请追问。",
                })
              }
            >
              使用推荐模板
            </button>
            <button
              type="button"
              className={agentSecondaryButtonClass}
              onClick={() => update({ system_prompt: "" })}
            >
              恢复空白模板
            </button>
          </div>
        </AgentSectionCard>
        <AgentSectionCard>
          <h2 className="font-semibold text-slate-950 dark:text-white">
            运行策略
          </h2>
          <div className="mt-4 space-y-4">
            <label className="block text-sm font-medium">
              触发方式
              <select
                className={agentFieldClass}
                value={values.trigger_mode}
                onChange={(event) =>
                  update({
                    trigger_mode: event.target
                      .value as AgentSettings["trigger_mode"],
                  })
                }
              >
                <option value="manual">手动生成</option>
                <option value="incoming_draft">收到消息生成草稿</option>
              </select>
            </label>
            <label className="block text-sm font-medium">
              最大工具轮次
              <input
                className={agentFieldClass}
                type="number"
                min="0"
                max="10"
                value={values.max_tool_rounds}
                onChange={(event) =>
                  update({ max_tool_rounds: Number(event.target.value) })
                }
              />
            </label>
            <label className="block text-sm font-medium">
              商品展示数量上限
              <input
                className={agentFieldClass}
                type="number"
                min="1"
                max="5"
                value={values.max_grounded_products}
                onChange={(event) =>
                  update({ max_grounded_products: Number(event.target.value) })
                }
              />
            </label>
          </div>
          <div className="mt-5 border-t border-slate-200 pt-4 dark:border-slate-700">
            <p className="text-sm font-semibold">工具白名单</p>
            <p className="mt-1 text-xs text-slate-500">
              商品服务启用和工具授权是独立条件；旧工具配置不会自动授权。
            </p>
            {tools.map((tool) => (
              <label
                className="mt-3 flex items-center gap-2 text-sm"
                key={tool.value}
              >
                <input
                  type="checkbox"
                  checked={values.allowed_tools.includes(tool.value)}
                  onChange={() =>
                    update({
                      allowed_tools: values.allowed_tools.includes(tool.value)
                        ? values.allowed_tools.filter(
                            (value) => value !== tool.value,
                          )
                        : [...values.allowed_tools, tool.value],
                    })
                  }
                />
                <span className="min-w-0">
                  <span className="block font-medium text-slate-900 dark:text-white">
                    {tool.label}
                  </span>
                  <code className="block break-all text-xs text-slate-500 dark:text-slate-300">
                    {tool.value}
                  </code>
                </span>
              </label>
            ))}
          </div>
        </AgentSectionCard>
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <button
          type="button"
          className={agentPrimaryButtonClass}
          onClick={() => void save()}
          disabled={!dirty || saving}
        >
          {saving ? (
            <Loader2 className="animate-spin" size={16} />
          ) : (
            <Save size={16} />
          )}
          保存提示词与策略
        </button>
        <button
          type="button"
          className={agentSecondaryButtonClass}
          onClick={() => setDrawer("platform")}
        >
          <ShieldCheck size={16} />
          平台安全摘要
        </button>
        <button
          type="button"
          className={agentSecondaryButtonClass}
          onClick={() => setDrawer("effective")}
        >
          <FileText size={16} />
          最终有效 Prompt 摘要
        </button>
        {dirty && (
          <span className="text-sm text-amber-700 dark:text-amber-300">
            存在未保存修改
          </span>
        )}
      </div>
      {drawer && (
        <div
          className="agent-drawer-backdrop fixed inset-0 z-50 flex justify-end bg-slate-950/40"
          role="dialog"
          aria-modal="true"
          onMouseDown={(event) => { if (event.target === event.currentTarget) setDrawer(null); }}
        >
          <aside className="agent-drawer-panel-right flex h-full w-full max-w-xl flex-col bg-white shadow-2xl dark:bg-slate-950">
            <header className="flex items-start justify-between border-b border-slate-200 p-5 dark:border-slate-800">
              <div>
                <p className="text-xs font-semibold tracking-[.16em] text-emerald-700 uppercase dark:text-emerald-300">
                  只读安全摘要
                </p>
                <h3 className="mt-1 font-semibold">
                  {drawer === "platform"
                    ? "平台安全 Prompt"
                    : "最终有效 Prompt"}
                </h3>
              </div>
              <button
                type="button"
                className="rounded-lg p-2 hover:bg-slate-100 dark:hover:bg-slate-800"
                onClick={() => setDrawer(null)}
                aria-label="关闭"
              >
                <X size={18} />
              </button>
            </header>
            <div className="min-h-0 flex-1 overflow-y-auto p-5 text-sm leading-6 text-slate-600 dark:text-slate-300">
              <p className="font-medium text-slate-900 dark:text-white">
                {drawer === "platform"
                  ? "安全规则由服务端强制附加，业务 Prompt 无法覆盖。"
                  : "最终有效 Prompt 由平台安全规则与当前业务 Prompt 组合生成。"}
              </p>
              <p className="mt-3">
                为避免在普通页面、Network 记录或运行 Trace
                暴露敏感提示词，此处只展示安全摘要，不返回完整文本。
              </p>
              <dl className="mt-5 space-y-3 rounded-xl bg-slate-50 p-4 dark:bg-slate-900">
                <div>
                  <dt className="text-xs text-slate-500">
                    当前业务 Prompt 长度
                  </dt>
                  <dd className="font-semibold">
                    {values.system_prompt.length} 字符
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-slate-500">配置版本</dt>
                  <dd className="font-semibold">
                    v{settings.settings_version}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-slate-500">允许工具数</dt>
                  <dd className="font-semibold">
                    {values.allowed_tools.length}
                  </dd>
                </div>
              </dl>
            </div>
          </aside>
        </div>
      )}
    </>
  );
}

function ProductServiceSettings({
  settings,
  onSaved,
}: {
  settings: AgentSettings;
  onSaved: (next: AgentSettings) => void;
}) {
  void settings;
  void onSaved;
  return <ProductSourceManager />;
}

function PricingPolicyEditor() {
  return (
    <AgentSectionCard>
      <h2 className="font-semibold text-slate-950 dark:text-white">价格策略已迁移到独立页面</h2>
      <p className="mt-2 text-sm text-slate-600 dark:text-slate-300">请使用侧栏“价格策略”进入完整配置；未填写正式业务参数时保持禁用。</p>
    </AgentSectionCard>
  );
}

function LegacyConfigClaimPanel({
  initial,
}: {
  initial: LegacyConfigSummary | null;
}) {
  const [confirm, setConfirm] = useState(false);
  const [second, setSecond] = useState(false);
  const claimable = Boolean(initial?.claimable);
  return (
    <AgentSectionCard>
      <div className="flex items-start gap-3">
        <ShieldCheck
          className="mt-0.5 text-amber-600 dark:text-amber-300"
          size={20}
        />
        <div>
          <h2 className="font-semibold text-slate-950 dark:text-white">
            Legacy Claim 安全预览
          </h2>
          <p className="mt-1 text-sm leading-6 text-slate-600 dark:text-slate-300">
            多个管理员可能同时看到此预览。不会展示 Key 或完整
            Prompt，也不会自动认领旧配置。
          </p>
        </div>
      </div>
      <dl className="mt-5 grid gap-3 sm:grid-cols-2">
        <div className="rounded-xl bg-slate-50 p-3 dark:bg-slate-950/35">
          <dt className="text-xs text-slate-500">待认领状态</dt>
          <dd className="mt-1 font-semibold">
            {claimable ? "存在可认领旧配置" : "暂无可认领旧配置"}
          </dd>
        </div>
        <div className="rounded-xl bg-slate-50 p-3 dark:bg-slate-950/35">
          <dt className="text-xs text-slate-500">安全摘要</dt>
          <dd className="mt-1 font-semibold">
            启用状态：{initial?.enabled ? "旧配置曾启用" : "旧配置未启用"} ·
            触发：
            {initial?.trigger_mode === "incoming_draft"
              ? "生成草稿"
              : "手动生成"}
          </dd>
        </div>
        <div className="rounded-xl bg-slate-50 p-3 dark:bg-slate-950/35">
          <dt className="text-xs text-slate-500">Credential 版本</dt>
          <dd className="mt-1 font-semibold">
            {initial?.credential_version
              ? `v${initial.credential_version}`
              : "不展示"}
          </dd>
        </div>
        <div className="rounded-xl bg-slate-50 p-3 dark:bg-slate-950/35">
          <dt className="text-xs text-slate-500">认领后安全默认值</dt>
          <dd className="mt-1 font-semibold">enabled=false · manual</dd>
        </div>
      </dl>
      <div className="mt-5 rounded-xl border border-slate-200 p-4 dark:border-slate-700">
        <label className="flex items-start gap-2 text-sm">
          <input
            className="mt-1"
            type="checkbox"
            checked={confirm}
            onChange={(event) => setConfirm(event.target.checked)}
          />
          我已理解这不是全局配置，且认领后仍保持停用与手动触发。
        </label>
        <label className="mt-3 flex items-start gap-2 text-sm">
          <input
            className="mt-1"
            type="checkbox"
            checked={second}
            onChange={(event) => setSecond(event.target.checked)}
          />
          我确认当前可能有其他管理员，认领动作必须由我主动再次确认。
        </label>
        <button
          type="button"
          className="mt-4 inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-slate-100 px-4 py-2 text-sm font-semibold text-slate-500 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-300"
          disabled={!claimable || !confirm || !second}
          onClick={() =>
            window.alert(
              "为保护当前环境，本轮只提供安全预览，未执行 Legacy Claim。",
            )
          }
        >
          仅安全预览：不执行认领
        </button>
      </div>
    </AgentSectionCard>
  );
}

export function AgentConfigPage() {
  const [params, setParams] = useSearchParams();
  const { user } = useAuthStore();
  const dashboard = useAgentDashboard();
  const [legacy, setLegacy] = useState<LegacyConfigSummary | null>(null);
  const section = (
    configSections.some(([key]) => key === params.get("section"))
      ? params.get("section")
      : "credentials"
  ) as ConfigSection;
  useEffect(() => {
    let active = true;
    void getLegacyConfigSummary()
      .then((value) => {
        if (active) setLegacy(value);
      })
      .catch(() => {
        if (active) setLegacy(null);
      });
    return () => {
      active = false;
    };
  }, []);
  const select = (next: ConfigSection) =>
    setParams({ section: next }, { replace: true });
  const update = (next: AgentSettings) => dashboard.load().then(() => next);
  if (!dashboard.settings)
    return (
      <AgentPageShell>
        <AgentPageHeader
          eyebrow="Agent 控制台"
          title="Agent 配置"
        />
        {dashboard.error ? (
          <SafeErrorPanel
            title="配置加载未完成"
            detail={dashboard.error}
            code="agent_config_load_failed"
          />
        ) : (
          <p className="text-sm text-slate-600 dark:text-slate-300">
            正在加载当前用户配置…
          </p>
        )}
      </AgentPageShell>
    );
  return (
    <AgentPageShell>
      <AgentPageHeader
        eyebrow="Agent 控制台"
        title="Agent 配置"
        actions={
          <button
            type="button"
            className={agentSecondaryButtonClass}
            onClick={() => void dashboard.load()}
          >
            <RefreshCw size={15} />
            刷新
          </button>
        }
      />
      <AgentScopeHeader
        settings={dashboard.settings}
        credentials={dashboard.credentials}
        metrics={dashboard.metrics}
        username={user?.username}
      />
      <div className="grid gap-4 xl:grid-cols-[220px_minmax(0,1fr)]">
        <nav
          className="h-fit rounded-2xl border border-slate-200 bg-white p-2 shadow-sm dark:border-slate-700 dark:bg-slate-800"
          aria-label="Agent 配置分区"
        >
          {configSections.map(([key, label, description]) => (
            <button
              type="button"
              key={key}
              onClick={() => select(key)}
              className={`w-full rounded-xl px-3 py-3 text-left transition ${section === key ? "bg-emerald-600 text-white shadow-sm" : "text-slate-700 hover:bg-slate-50 dark:text-slate-200 dark:hover:bg-slate-700/60"}`}
            >
              <span className="block text-sm font-semibold">{label}</span>
              <span
                className={`mt-1 block text-xs ${section === key ? "text-emerald-100" : "text-slate-500 dark:text-slate-400"}`}
              >
                {description}
              </span>
            </button>
          ))}
        </nav>
        <div className="min-w-0 space-y-4">
          {section === "credentials" && (
            <>
              <ModelSettings settings={dashboard.settings} onSaved={update} />
              <CredentialManager />
            </>
          )}
          {section === "prompt" && (
            <PromptPolicyEditor
              settings={dashboard.settings}
              onSaved={update}
            />
          )}{" "}
          {section === "product" && (
            <ProductServiceSettings
              settings={dashboard.settings}
              onSaved={update}
            />
          )}{" "}
          {section === "pricing" && <PricingPolicyEditor />}{" "}
          {section === "legacy" && <LegacyConfigClaimPanel initial={legacy} />}
        </div>
      </div>
    </AgentPageShell>
  );
}

export function AgentRunsPage() {
  const navigate = useNavigate();
  const { user } = useAuthStore();
  const dashboard = useAgentDashboard();
  const [rows, setRows] = useState<AgentRunLog[]>([]);
  const [providerRows,setProviderRows]=useState<AgentProviderCallLog[]>([]);
  const [toolRows,setToolRows]=useState<AgentToolCallLog[]>([]);
  const [tab,setTab]=useState<'runs'|'providers'|'tools'>('runs');
  const [status, setStatus] = useState("");
  const [source, setSource] = useState("");
  const [range, setRange] = useState("24h");
  const [query, setQuery] = useState("");
  const [pageNumber, setPageNumber] = useState(1);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<AgentRunLog | null>(null);
  const load = useCallback(async () => {
    try {
      setLoading(true);
      const hours = range === "24h" ? 24 : range === "7d" ? 24 * 7 : 24 * 30;
      const startTime = new Date(Date.now() - hours * 3_600_000).toISOString();
      if(tab==='runs') { const result = await getAgentRuns({ page: pageNumber, page_size: 20, status, source, start_time: startTime, q: query.trim() }); setRows(result.items); setTotal(result.total); }
      else if(tab==='providers') { const result=await getAgentProviderCalls({page:pageNumber,page_size:20,status:status?(status==='generated'?'success':'failed'):undefined,start_time:startTime,run_source:source||undefined,q:query.trim()||undefined});setProviderRows(result.items);setTotal(result.total); }
      else { const result=await getAgentToolCalls({page:pageNumber,page_size:20,status:status?(status==='generated'?'success':'failed'):undefined,start_time:startTime,source:source||undefined,tool_name:query.trim()||undefined});setToolRows(result.items);setTotal(result.total); }
      setError(null);
    } catch (cause) {
      setError(getApiErrorMessage(cause, "运行记录暂时不可用"));
    } finally {
      setLoading(false);
    }
  }, [pageNumber, query, range, source, status, tab]);
  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => {
    const onVisibility = () => { if (!document.hidden) void load(); };
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("focus", onVisibility);
    return () => { document.removeEventListener("visibilitychange", onVisibility); window.removeEventListener("focus", onVisibility); };
  }, [load]);
  return (
    <AgentPageShell workspace>
      <div className="flex h-full min-h-0 flex-col gap-4">
      <AgentPageHeader
        eyebrow="Agent 控制台"
        title="运行记录"
        actions={<div className="grid grid-cols-3 gap-x-5 gap-y-1 text-xs lg:grid-cols-6"><HeaderValue label="当前 Agent" value={user?.username || "当前用户"}/><HeaderValue label="作用域" value="当前平台用户"/><HeaderValue label="Agent 状态" value={dashboard.settings?.enabled ? "启用" : "停用"}/><HeaderValue label="触发方式" value={dashboard.settings?.trigger_mode === "incoming_draft" ? "消息草稿" : "手动调试"}/><HeaderValue label="Credential" value={dashboard.credentials.find(item => item.active)?.last_test_status === "healthy" ? "健康" : "异常"}/><HeaderValue label="商品服务" value={dashboard.settings?.active_product_source_id ? "已配置" : "未配置"}/></div>}
      />
      <AgentSectionCard className="flex min-h-0 flex-1 flex-col overflow-hidden p-0">
        <div className="flex shrink-0 items-center justify-between gap-4 border-b border-slate-200 bg-[linear-gradient(100deg,rgba(248,250,252,.98),rgba(240,249,255,.86))] p-3 dark:border-slate-700 dark:bg-slate-900">
          <div className="flex shrink-0 gap-1 rounded-xl border border-slate-200 bg-white/80 p-1 shadow-sm" role="tablist">{([['runs','任务记录'],['providers','模型调用记录'],['tools','工具调用记录']] as const).map(([key,label])=><button key={key} type="button" role="tab" aria-selected={tab===key} className={`inline-flex items-center gap-2 rounded-lg px-4 py-2 text-xs font-bold transition ${tab===key?'bg-slate-900 text-white shadow-md shadow-slate-900/15':'text-slate-500 hover:bg-slate-100 hover:text-slate-800'}`} onClick={()=>{setPageNumber(1);setTab(key)}}>{key==='runs'?<ListTree size={14}/>:key==='providers'?<Cpu size={14}/>:<Wrench size={14}/>} {label}</button>)}</div>
        <div className="grid min-w-0 flex-1 grid-cols-[minmax(120px,.65fr)_minmax(135px,.75fr)_minmax(155px,.85fr)_minmax(260px,1.5fr)] gap-2">
          <InlineFilter label="状态">
            <select
              id="agent-runs-status"
              name="status"
              value={status}
              onChange={(event) => { setPageNumber(1); setStatus(event.target.value); }}
            >
              <option value="">全部</option>
              <option value="generated">成功</option>
              <option value="failed">失败</option>
            </select>
          </InlineFilter>
          <InlineFilter label="来源">
            <select
              id="agent-runs-source"
              name="source"
              value={source}
              onChange={(event) => { setPageNumber(1); setSource(event.target.value); }}
            >
              <option value="">全部</option>
              <option value="message">消息触发</option>
              <option value="debug_console">调试台</option>
            </select>
          </InlineFilter>
          <InlineFilter label="时间范围">
            <select id="agent-runs-range" name="range" value={range} onChange={(event) => { setPageNumber(1); setRange(event.target.value); }}>
              <option value="24h">最近 24 小时</option>
              <option value="7d">最近 7 天</option>
              <option value="30d">最近 30 天</option>
            </select>
          </InlineFilter>
          <InlineFilter label="搜索">
            <Search className="ml-3 shrink-0 text-slate-400" size={14}/>
            <input
              id="agent-runs-query"
              name="q"
              placeholder="搜索 Session、消息、模型或错误类型"
              value={query}
              onChange={(event) => { setPageNumber(1); setQuery(event.target.value); }}
            />
          </InlineFilter>
        </div>
        </div>
      {error && (
        <SafeErrorPanel
          title="运行记录加载未完成"
          detail={error}
          code="agent_runs_load_failed"
        />
      )}
        {tab !== 'runs' ? (loading?<p className="min-h-0 flex-1 p-6 text-sm text-slate-600">正在加载调用记录…</p>:<div className="min-h-0 flex-1 overflow-auto"><table className="w-full min-w-[1500px] text-xs"><thead className="sticky top-0 z-10 bg-slate-100/95 text-left text-[11px] font-bold uppercase tracking-wide text-slate-500 shadow-[0_1px_0_rgba(148,163,184,.25)]"><tr>{(tab==='providers'?['Provider Call ID','Run','Session','phase / attempt','Provider / Model','状态','输入 Token','输出 Token','缓存 Token','缓存率','latency','finish reason','完成时间']:['Tool Call ID','Run','Session','稳定工具名','Tool Group','状态','attempt','latency','result count','error code','完成时间']).map((label)=><th className="px-4 py-3" key={label}>{label}</th>)}</tr></thead><tbody>{tab==='providers'?providerRows.map((row)=><tr className="border-t border-slate-100 transition odd:bg-white even:bg-slate-50/35 hover:bg-sky-50/60" key={row.id}><td className="px-4 py-3 font-semibold">#{row.id}</td><td className="px-4 py-3"><button className="rounded-md bg-emerald-50 px-2 py-1 font-bold text-emerald-700 hover:bg-emerald-100" onClick={()=>{setPageNumber(1);setTab('runs');setQuery(String(row.agent_run_id||''))}}>#{row.agent_run_id||'—'}</button></td><td className="max-w-[140px] truncate px-4 py-3 font-mono text-[11px]" title={row.debug_session_id||String(row.conversation_id||'')}>{row.debug_session_id?.slice(0,8)||row.conversation_id||'—'}</td><td className="px-4 py-3">{row.phase||row.request_type} / {row.attempt}</td><td className="px-4 py-3 font-medium">{row.provider_preset} / {row.model}</td><td className="px-4 py-3"><CallStatusTag success={row.success}/></td><td className="px-4 py-3 tabular-nums">{row.prompt_tokens??'—'}</td><td className="px-4 py-3 tabular-nums">{row.completion_tokens??'—'}</td><td className="px-4 py-3 tabular-nums">{row.cached_prompt_tokens??'—'}</td><td className="px-4 py-3 tabular-nums">{row.prompt_tokens?`${(((row.cached_prompt_tokens||0)/row.prompt_tokens)*100).toFixed(1)}%`:'—'}</td><td className="px-4 py-3 tabular-nums">{formatDuration(row.latency_ms)}</td><td className="px-4 py-3">{row.finish_reason||'—'}</td><td className="px-4 py-3 text-[11px] text-slate-500">{date(row.finished_at)}</td></tr>):toolRows.map((row)=><tr className="border-t border-slate-100 transition odd:bg-white even:bg-slate-50/35 hover:bg-sky-50/60" key={row.id}><td className="px-4 py-3 font-semibold">#{row.id}</td><td className="px-4 py-3"><button className="rounded-md bg-emerald-50 px-2 py-1 font-bold text-emerald-700 hover:bg-emerald-100" onClick={()=>{setPageNumber(1);setTab('runs');setQuery(String(row.agent_run_id))}}>#{row.agent_run_id}</button></td><td className="max-w-[140px] truncate px-4 py-3 font-mono text-[11px]" title={row.debug_session_id||String(row.conversation_id||'')}>{row.debug_session_id?.slice(0,8)||row.conversation_id||'—'}</td><td className="px-4 py-3 font-mono text-[11px] font-semibold text-slate-700">{row.tool_name}</td><td className="px-4 py-3">{row.tool_group||'—'}</td><td className="px-4 py-3"><CallStatusTag success={row.success}/></td><td className="px-4 py-3 tabular-nums">{row.attempt}</td><td className="px-4 py-3 tabular-nums">{formatDuration(row.latency_ms)}</td><td className="px-4 py-3 tabular-nums">{row.result_count??'—'}</td><td className="px-4 py-3">{row.error_code||'—'}</td><td className="px-4 py-3 text-[11px] text-slate-500">{date(row.created_at)}</td></tr>)}</tbody></table></div>) : loading ? (
          <p className="min-h-0 flex-1 p-6 text-sm text-slate-600 dark:text-slate-300">
            正在加载 Run…
          </p>
        ) : rows.length === 0 ? (
          <div className="min-h-0 flex-1 p-5">
            <CompactEmpty
              title="没有匹配的 Run"
              description="调整筛选条件，或前往隔离 Debug 创建安全验证记录。"
              action={
                <button
                  type="button"
                  className={agentSecondaryButtonClass}
                  onClick={() => navigate("/admin/agent/debug")}
                >
                  打开 Debug
                </button>
              }
            />
          </div>
        ) : (
          <div className="min-h-0 flex-1 overflow-auto">
            <table className="w-full min-w-[1520px] text-xs">
              <thead className="sticky top-0 z-10 bg-slate-100/95 text-left text-[11px] font-bold uppercase tracking-wide text-slate-500 shadow-[0_1px_0_rgba(148,163,184,.25)] dark:bg-slate-950 dark:text-slate-300">
                <tr>
                  {[
                    "Session",
                    "Run",
                    "状态",
                    "Provider / Model",
                    "Provider 次数",
                    "Tool 次数",
                    "输入 Token",
                    "输出 Token",
                    "缓存 Token",
                    "缓存率",
                    "总 Token",
                    "耗时",
                    "完成时间",
                    "操作",
                  ].map((label) => (
                    <th className="px-4 py-3 font-semibold" key={label}>
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr
                    className="border-t border-slate-100 transition odd:bg-white even:bg-slate-50/35 hover:bg-sky-50/60 dark:border-slate-700/80 dark:odd:bg-slate-900 dark:even:bg-slate-900/70"
                    key={row.id}
                  >
                    <td className="max-w-[140px] truncate px-4 py-3" title={row.debug_session_id||String(row.conversation_id)}>{row.debug_session_id?.slice(0,8)||row.conversation_id}</td>
                    <td className="px-4 py-3"><span className="rounded-md bg-slate-100 px-2 py-1 font-bold text-slate-700">#{row.id}</span></td>
                    <td className="px-4 py-3">
                      <AgentStatusTag value={row.status} />
                    </td>
                    <td className="max-w-[220px] truncate px-4 py-3 font-medium">
                      DeepSeek / {row.model}
                    </td>
                    <td className="px-4 py-3">{row.provider_call_count}</td>
                    <td className="px-4 py-3">{row.tool_call_count}</td>
                    <td className="px-4 py-3 tabular-nums">{row.prompt_tokens}</td>
                    <td className="px-4 py-3 tabular-nums">{row.completion_tokens}</td>
                    <td className="px-4 py-3 tabular-nums">{row.cached_prompt_tokens || "—"}</td>
                    <td className="px-4 py-3 tabular-nums">{row.prompt_tokens ? `${((row.cached_prompt_tokens / row.prompt_tokens) * 100).toFixed(1)}%` : "—"}</td>
                    <td className="px-4 py-3 tabular-nums">{row.total_tokens}</td>
                    <td className="px-4 py-3 text-[11px] text-slate-500">
                      {formatDuration(row.total_duration_ms ?? row.processing_duration_ms)}
                    </td>
                    <td className="px-4 py-3 text-xs">{date(row.completed_at ?? row.finished_at)}</td>
                    <td className="px-4 py-3">
                      <button
                        type="button"
                        className="rounded-md border border-slate-200 bg-white px-2.5 py-1.5 text-[11px] font-bold text-slate-700 shadow-sm transition hover:border-emerald-300 hover:text-emerald-700 dark:text-emerald-300"
                        onClick={() => setSelected(row)}
                      >
                        查看详情
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="flex shrink-0 items-center justify-between border-t border-slate-200 bg-white px-4 py-3 text-sm dark:border-slate-700 dark:bg-slate-900"><span>共 {total} 条 · 第 {pageNumber} / {Math.max(1,Math.ceil(total/20))} 页</span><AgentPagination currentPage={pageNumber} totalPages={Math.max(1,Math.ceil(total/20))} onPageChange={setPageNumber}/></div>
      </AgentSectionCard>
      {selected && (
        <div
          className="agent-drawer-backdrop fixed inset-0 z-50 flex justify-end bg-slate-950/40"
          role="dialog"
          aria-modal="true"
          aria-label="Run 详情"
          onMouseDown={(event) => { if (event.target === event.currentTarget) setSelected(null); }}
        >
          <aside className="agent-drawer-panel-right flex h-full w-full max-w-2xl flex-col bg-white shadow-2xl dark:bg-slate-950">
            <header className="flex items-start justify-between border-b border-slate-200 p-5 dark:border-slate-800">
              <div>
                <p className="text-xs font-semibold tracking-[.16em] text-emerald-700 uppercase dark:text-emerald-300">
                  Run #{selected.id}
                </p>
                <h2 className="mt-1 font-semibold text-slate-950 dark:text-white">
                  运行摘要
                </h2>
              </div>
              <button
                type="button"
                className="rounded-lg p-2 hover:bg-slate-100 dark:hover:bg-slate-800"
                onClick={() => setSelected(null)}
                aria-label="关闭"
              >
                <X size={18} />
              </button>
            </header>
            <div className="min-h-0 flex-1 overflow-y-auto p-5">
              <dl className="grid gap-3 sm:grid-cols-2">
                {[
                  ["状态", selected.status],
                  ["来源", sourceLabel(selected.run_source)],
                  ["模型", selected.model],
                  ["凭据版本", `v${selected.credential_version}`],
                  ["Provider Calls", String(selected.provider_call_count)],
                  ["Tool Calls", String(selected.tool_call_count)],
                  ["输入 Token", String(selected.prompt_tokens)],
                  ["输出 Token", String(selected.completion_tokens)],
                  ["缓存 Token", selected.cached_prompt_tokens ? String(selected.cached_prompt_tokens) : "—"],
                  ["总 Token", String(selected.total_tokens)],
                  ["客户端到服务端", formatDuration(selected.client_to_server_latency_ms)],
                  ["排队等待", formatDuration(selected.queue_duration_ms)],
                  ["实际处理", formatDuration(selected.processing_duration_ms)],
                  ["总耗时", formatDuration(selected.total_duration_ms)],
                  ["配置版本", "已脱敏记录"],
                ].map(([label, value]) => (
                  <div
                    className="rounded-xl bg-slate-50 p-3 dark:bg-slate-900"
                    key={label}
                  >
                    <dt className="text-xs text-slate-500">{label}</dt>
                    <dd className="mt-1 font-semibold">{value}</dd>
                  </div>
                ))}
              </dl>
              {selected.error_code && (
                <div className="mt-5">
                  <SafeErrorPanel
                    title={
                      presentAgentError(selected.error_code)?.message ||
                      "运行失败"
                    }
                    detail={presentAgentError(selected.error_code)?.safe_detail}
                    code={selected.error_code}
                    retryable={
                      presentAgentError(selected.error_code)?.retryable
                    }
                    action={presentAgentError(selected.error_code)?.action}
                  />
                </div>
              )}
              <div className="mt-5 rounded-xl border border-slate-200 p-4 text-sm dark:border-slate-700">
                <p className="font-semibold">安全详情</p>
                <p className="mt-2 leading-6 text-slate-600 dark:text-slate-300">
                  本页不返回 Key、Cookie、Token、完整 Prompt、raw_json
                  或商品原始响应。Provider / Tool 调用以脱敏聚合形式呈现。
                </p>
              </div>
              {selected.debug_session_id && (
                <button
                  type="button"
                  className={`${agentSecondaryButtonClass} mt-5`}
                  onClick={() =>
                    navigate(
                      `/admin/agent/debug?session_id=${encodeURIComponent(selected.debug_session_id!)}&run_id=${selected.id}`,
                    )
                  }
                >
                  在 Debug 中查看执行步骤
                </button>
              )}
            </div>
          </aside>
        </div>
      )}
      </div>
    </AgentPageShell>
  );
}
