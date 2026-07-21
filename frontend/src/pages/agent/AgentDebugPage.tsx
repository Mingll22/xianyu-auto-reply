import {
  startTransition,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
} from "react";
import { useNavigate } from "react-router-dom";
import {
  Archive,
  ChevronDown,
  ChevronRight,
  Clipboard,
  Link2,
  Loader2,
  MessageSquareText,
  MoreHorizontal,
  PackageSearch,
  PanelLeftClose,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  SendHorizontal,
  Sparkles,
} from "lucide-react";
import {
  archiveAgentDebugSession,
  getAgentCredentials,
  getAgentDebugRuns,
  getAgentDebugSession,
  getAgentDebugTrace,
  getAgentSettings,
  getProductCatalogHealth,
  listAgentDebugSessions,
  renameAgentDebugSession,
  rerunAgentDebugRun,
  runAgentDebug,
  searchAgentDebugItems,
  searchAgentDebugSourceConversations,
  type AgentCredential,
  type AgentSettings,
  type DebugHistoricalTrace,
  type DebugRunHistory,
  type DebugSession,
  type DebugLinkedItem,
  type DebugSourceConversation,
  type DebugSessionListItem,
  type DebugTraceEvent,
  updateAgentDebugSessionLinkedItem,
} from "@/api/agent";
import { useAuthStore } from "@/store/authStore";
import { getApiErrorMessage } from "@/utils/apiError";
import { copyToClipboard } from "@/utils/clipboard";
import { normalizeChatPlainText } from "@/utils/plainText";
import { presentAgentError } from "./agentErrorPresentation";
import { AgentExecutionStepDrawer } from "./AgentExecutionStepDrawer";
import { AgentExecutionStepTimeline } from "./AgentExecutionStepTimeline";
import {
  AgentFeedbackNotice,
  AgentPageShell,
  AgentStatusTag,
  CompactEmpty,
  SafeErrorPanel,
  SectionHelp,
  agentFieldClass,
  agentSecondaryButtonClass,
} from "./AgentPageLayout";
import {
  AGENT_DEBUG_SESSION_STORAGE_KEY,
  getInitialDebugSession,
  isDebugSessionNotFound,
} from "./agentDebugSessionState";
import { runAfterAuthHydration } from "./agentDebugHydrationPolicy";
import { shouldSubmitDebugComposer } from "./agentDebugComposer";
import {
  appendUniquePage,
  collapseSupersededRunMessages,
  mergeLatestPage,
  visibleSegment,
} from "./agentDebugCollections";
import { getDebugPollDelay } from "./agentDebugPolling";
import {
  AGENT_DEBUG_LAYOUT_STORAGE_KEY,
  DEFAULT_AGENT_DEBUG_LAYOUT,
  clampPanelWidth,
  parseAgentDebugLayout,
  saveAgentDebugLayout,
  type AgentDebugLayoutPreference,
} from "./agentDebugLayout";

type ResourceState =
  | "initial"
  | "loading"
  | "refreshing"
  | "empty"
  | "ready"
  | "running"
  | "stale"
  | "partial"
  | "failed";

const linkedBuyerQuestions = [
  [
    "商品",
    [
      "这款还有货吗？",
      "这款拍子怎么样？",
      "这款适合新手吗？",
      "这款适合什么水平的球友？",
      "这两款有什么区别？",
      "还有其他颜色或型号吗？",
    ],
  ],
  [
    "价格",
    [
      "这款多少钱？",
      "最低多少钱？",
      "还能便宜一点吗？",
      "两件一起买能优惠吗？",
    ],
  ],
  [
    "交易政策",
    ["包邮吗？", "大概什么时候发货？", "支持退货吗？", "有问题怎么售后？"],
  ],
] as const;
const unlinkedBuyerQuestions = [
  [
    "商品",
    [
      "Wilson Clash V3 还有吗？",
      "这款适合新手吗？",
      "这两款有什么区别？",
      "还有其他颜色或型号吗？",
    ],
  ],
  [
    "价格",
    [
      "这款多少钱？",
      "最低多少钱？",
      "还能便宜一点吗？",
      "两件一起买能优惠吗？",
    ],
  ],
  [
    "交易政策",
    ["包邮吗？", "大概什么时候发货？", "支持退货吗？", "有问题怎么售后？"],
  ],
] as const;

const date = (value?: string | null) =>
  value ? new Date(value).toLocaleString() : "—";
const duration = (value?: number | null) =>
  value == null
    ? "—"
    : value < 1000
      ? `${value} ms`
      : `${(value / 1000).toFixed(1)} s`;
const isRunningStatus = (status?: string | null) =>
  status === "queued" || status === "running" || status === "in_progress";
const isFailedStatus = (status?: string | null) =>
  Boolean(
    status &&
    !["queued", "running", "in_progress", "generated"].includes(status),
  );
const statusLabel = (value?: string | null) =>
  value === "generated"
    ? "已生成"
    : isRunningStatus(value)
      ? "运行中"
      : value
        ? "失败"
        : "未运行";

function PanelSeparator({
  side,
  value,
  onChange,
  onReset,
}: {
  side: "left" | "right";
  value: number;
  onChange: (value: number) => void;
  onReset: () => void;
}) {
  const drag = useRef<{ startX: number; startWidth: number } | null>(null);
  const onPointerDown = (event: ReactPointerEvent<HTMLButtonElement>) => {
    drag.current = { startX: event.clientX, startWidth: value };
    event.currentTarget.setPointerCapture(event.pointerId);
  };
  const onPointerMove = (event: ReactPointerEvent<HTMLButtonElement>) => {
    if (!drag.current) return;
    const delta = event.clientX - drag.current.startX;
    onChange(
      clampPanelWidth(
        drag.current.startWidth + (side === "left" ? delta : -delta),
        side,
      ),
    );
  };
  return (
    <button
      type="button"
      className="agent-separator"
      role="separator"
      aria-orientation="vertical"
      aria-label={`调整${side === "left" ? "会话导航" : "执行追踪"}宽度`}
      aria-valuemin={side === "left" ? 248 : 340}
      aria-valuemax={side === "left" ? 420 : 600}
      aria-valuenow={value}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={() => {
        drag.current = null;
      }}
      onDoubleClick={onReset}
      onKeyDown={(event) => {
        if (!["ArrowLeft", "ArrowRight", "Home"].includes(event.key)) return;
        event.preventDefault();
        if (event.key === "Home") return onReset();
        const direction = event.key === "ArrowLeft" ? -1 : 1;
        onChange(
          clampPanelWidth(
            value + direction * (side === "left" ? 16 : -16),
            side,
          ),
        );
      }}
    />
  );
}

function HeaderFact({
  label,
  value,
  tone = "normal",
}: {
  label: string;
  value: string;
  tone?: "normal" | "success" | "warning";
}) {
  return (
    <span className="flex items-center gap-1 whitespace-nowrap text-xs">
      <span className="text-slate-500 dark:text-slate-400">{label}</span>
      <strong
        className={
          tone === "success"
            ? "text-emerald-700 dark:text-emerald-300"
            : tone === "warning"
              ? "text-amber-700 dark:text-amber-300"
              : "text-slate-800 dark:text-slate-100"
        }
      >
        {value}
      </strong>
    </span>
  );
}

function RunFailure({
  run,
  blockedCandidate,
  failureReason,
  busy,
  onRerun,
  onNavigate,
  onOpenFailure,
}: {
  run: DebugRunHistory;
  blockedCandidate?: string | null;
  failureReason?: string | null;
  busy: boolean;
  onRerun: () => void;
  onNavigate: (path: string) => void;
  onOpenFailure?: () => void;
}) {
  const error = presentAgentError(run.error_code, run.error);
  const configTarget =
    error?.code === "source_not_configured" ||
    error?.code === "source_schema_invalid"
      ? "/admin/agent/config?section=product"
      : error?.code === "provider_auth_failed"
        ? "/admin/agent/config?section=credentials"
        : null;
  return (
    <section
      role="alert"
      className="grid min-h-[132px] grid-cols-[minmax(0,1fr)_auto] items-stretch gap-5 border-l-4 border-rose-500 bg-[linear-gradient(120deg,rgba(255,241,242,.98),rgba(255,255,255,.96))] px-5 py-4 text-sm text-rose-950 dark:bg-rose-950/20 dark:text-rose-100"
    >
      <div className="min-w-0 self-center">
        <div className="flex items-center gap-2"><span className="rounded-full bg-rose-100 px-2 py-0.5 text-[11px] font-bold uppercase tracking-wide text-rose-700">Failed</span><p className="font-semibold">{error?.message || "本次运行未生成回答"}</p></div>
        <p className="mt-2 leading-6 opacity-90">{error?.safe_detail || "运行在生成最终回答前结束。"}</p>
        {blockedCandidate && (
          <div className="mt-3 rounded-xl border border-rose-200/80 bg-white/85 px-3.5 py-3 shadow-sm dark:border-rose-900 dark:bg-slate-950/30">
            <p className="text-[10px] font-bold uppercase tracking-[.14em] text-rose-600 dark:text-rose-300">被拦截的候选回复（安全投影）</p>
            <p className="mt-1.5 whitespace-pre-wrap break-words leading-6 text-slate-900 dark:text-slate-100">{normalizeChatPlainText(blockedCandidate)}</p>
            {failureReason && <p className="mt-2 border-t border-rose-100 pt-2 text-xs leading-5 text-rose-800 dark:border-rose-900/70 dark:text-rose-200">拦截原因：{failureReason}</p>}
          </div>
        )}
        <p className="mt-2 inline-flex rounded-lg bg-white/75 px-2.5 py-1.5 text-xs opacity-75 shadow-sm dark:bg-slate-950/25">{error?.action} · <span className="ml-1 font-mono">{error?.code || run.error_code || "agent_run_failed"}</span></p>
      </div>
      <div className="flex min-w-[136px] flex-col items-stretch justify-center gap-2 border-l border-rose-200/70 pl-5">
        <button
          type="button"
          className={agentSecondaryButtonClass}
          disabled={busy}
          onClick={onRerun}
        >
          {busy ? (
            <Loader2 className="animate-spin" size={14} />
          ) : (
            <RefreshCw size={14} />
          )}
          重新运行
        </button>
        {configTarget && (
          <button
            type="button"
            className={agentSecondaryButtonClass}
            onClick={() => onNavigate(configTarget)}
          >
            前往相关配置
          </button>
        )}
        {onOpenFailure && (
          <button type="button" className="inline-flex items-center gap-2 rounded-lg bg-rose-700 px-3 py-2 text-sm font-semibold text-white shadow-sm transition hover:bg-rose-800 focus:outline-none focus:ring-2 focus:ring-rose-500/40" onClick={onOpenFailure}>
            查看失败 Step
          </button>
        )}
      </div>
    </section>
  );
}

function preferredFailureStep(steps: DebugTraceEvent[]): DebugTraceEvent | null {
  const failed = [...steps].reverse().filter((step) => step.status === "failed");
  return (
    failed.find(
      (step) =>
        Boolean(step.detail?.validation_code) &&
        !step.detail?.terminal_inferred,
    ) ||
    failed[0] ||
    null
  );
}

export function blockedCandidateFromTrace(steps: DebugTraceEvent[]): string | null {
  for (const step of [...steps].reverse()) {
    if (step.status !== "failed") continue;
    const candidate = step.detail?.candidate_answer;
    if (typeof candidate === "string" && candidate.trim()) return candidate.trim();
  }
  return null;
}

const sleep = (ms: number) =>
  new Promise<void>((resolve) => window.setTimeout(resolve, ms));

type LoadSessionOptions = {
  preferredRunId?: number | null;
};

export function AgentDebugPage() {
  const navigate = useNavigate();
  const { _hasHydrated: authReady } = useAuthStore();
  const initial = useRef(
    getInitialDebugSession(
      window.location.search,
      localStorage.getItem(AGENT_DEBUG_SESSION_STORAGE_KEY),
    ),
  );
  const [settings, setSettings] = useState<AgentSettings | null>(null);
  const [productSourceName, setProductSourceName] = useState<string | null>(
    null,
  );
  const [credentials, setCredentials] = useState<AgentCredential[]>([]);
  const [sessions, setSessions] = useState<DebugSessionListItem[]>([]);
  const [sessionTotal, setSessionTotal] = useState(0);
  const [sessionPage, setSessionPage] = useState(1);
  const [sessionState, setSessionState] = useState<ResourceState>("initial");
  const [query, setQuery] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [showArchived, setShowArchived] = useState(false);
  const [selectedSession, setSelectedSession] = useState<string | null>(
    initial.current.sessionId,
  );
  const [history, setHistory] = useState<DebugSession | null>(null);
  const [historyState, setHistoryState] = useState<ResourceState>("initial");
  const [runs, setRuns] = useState<DebugRunHistory[]>([]);
  const [, setRunTotal] = useState(0);
  const [selectedRun, setSelectedRun] = useState<number | null>(
    () =>
      Number(new URLSearchParams(window.location.search).get("run_id")) || null,
  );
  const [runSummaryOpen, setRunSummaryOpen] = useState(false);
  const [trace, setTrace] = useState<DebugHistoricalTrace | null>(null);
  const [traceState, setTraceState] = useState<ResourceState>("initial");
  const [selectedStep, setSelectedStep] = useState<DebugTraceEvent | null>(
    null,
  );
  const [traceVisible, setTraceVisible] = useState(120);
  const [itemQuery, setItemQuery] = useState("");
  const [itemOptions, setItemOptions] = useState<DebugLinkedItem[]>([]);
  const [selectedLinkedItem, setSelectedLinkedItem] =
    useState<DebugLinkedItem | null>(null);
  const [itemBusy, setItemBusy] = useState(false);
  const [itemPopoverOpen, setItemPopoverOpen] = useState(false);
  const [sourceQuery, setSourceQuery] = useState("");
  const [sourceOptions, setSourceOptions] = useState<DebugSourceConversation[]>([]);
  const [selectedSource, setSelectedSource] = useState<DebugSourceConversation | null>(null);
  const [sourceBusy, setSourceBusy] = useState(false);
  const [sourcePopoverOpen, setSourcePopoverOpen] = useState(false);
  const [quickQuestionsOpen, setQuickQuestionsOpen] = useState(false);
  const [openSessionMenu, setOpenSessionMenu] = useState<string | null>(null);
  const [input, setInput] = useState(() =>
    (new URLSearchParams(window.location.search).get("question") || "").slice(
      0,
      1000,
    ),
  );
  const [running, setRunning] = useState(false);
  const [rerunBusy, setRerunBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [layout, setLayout] = useState<AgentDebugLayoutPreference>(() =>
    parseAgentDebugLayout(localStorage.getItem(AGENT_DEBUG_LAYOUT_STORAGE_KEY)),
  );
  const selectedSessionRef = useRef(selectedSession);
  const selectedRunRef = useRef(selectedRun);
  const sessionsRef = useRef(sessions);
  const historyRef = useRef(history);
  const traceRef = useRef(trace);
  const sessionsRequest = useRef(0);
  const sessionRequest = useRef(0);
  const traceRequest = useRef(0);
  const submittingRef = useRef(false);
  const rerunBusyRef = useRef(false);
  const composingRef = useRef(false);
  const messageViewport = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const nearBottom = useRef(true);

  useEffect(() => {
    selectedSessionRef.current = selectedSession;
  }, [selectedSession]);
  useEffect(() => {
    selectedRunRef.current = selectedRun;
  }, [selectedRun]);
  useEffect(() => {
    sessionsRef.current = sessions;
  }, [sessions]);
  useEffect(() => {
    historyRef.current = history;
  }, [history]);
  useEffect(() => {
    traceRef.current = trace;
  }, [trace]);
  useEffect(() => {
    saveAgentDebugLayout(layout);
  }, [layout]);
  useEffect(() => {
    setOpenSessionMenu(null);
    setItemPopoverOpen(false);
    setSourcePopoverOpen(false);
  }, [selectedSession]);
  useEffect(() => {
    if (!openSessionMenu) return;
    const timer = window.setTimeout(() => setOpenSessionMenu(null), 6_000);
    const close = (event: Event) => {
      if (
        !(event.target as Element | null)?.closest("[data-session-menu-root]")
      )
        setOpenSessionMenu(null);
    };
    const key = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpenSessionMenu(null);
    };
    document.addEventListener("pointerdown", close);
    document.addEventListener("scroll", close, true);
    document.addEventListener("keydown", key);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("pointerdown", close);
      document.removeEventListener("scroll", close, true);
      document.removeEventListener("keydown", key);
    };
  }, [openSessionMenu]);
  useEffect(() => {
    if (!itemPopoverOpen) return;
    const timer = window.setTimeout(() => setItemPopoverOpen(false), 8_000);
    const close = (event: Event) => {
      if (
        !(event.target as Element | null)?.closest("[data-item-popover-root]")
      )
        setItemPopoverOpen(false);
    };
    const key = (event: KeyboardEvent) => {
      if (event.key === "Escape") setItemPopoverOpen(false);
    };
    document.addEventListener("pointerdown", close);
    document.addEventListener("keydown", key);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("pointerdown", close);
      document.removeEventListener("keydown", key);
    };
  }, [itemPopoverOpen]);
  useEffect(() => {
    if (!sourcePopoverOpen) return;
    const close = (event: Event) => {
      if (!(event.target as Element | null)?.closest("[data-source-popover-root]"))
        setSourcePopoverOpen(false);
    };
    const key = (event: KeyboardEvent) => {
      if (event.key === "Escape") setSourcePopoverOpen(false);
    };
    document.addEventListener("pointerdown", close);
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("pointerdown", close);
      document.removeEventListener("keydown", key);
    };
  }, [sourcePopoverOpen]);
  useEffect(() => {
    if (!quickQuestionsOpen) return;
    const timer = window.setTimeout(() => setQuickQuestionsOpen(false), 6_000);
    const close = (event: Event) => {
      if (
        !(event.target as Element | null)?.closest("[data-quick-question-root]")
      )
        setQuickQuestionsOpen(false);
    };
    const key = (event: KeyboardEvent) => {
      if (event.key === "Escape") setQuickQuestionsOpen(false);
    };
    document.addEventListener("pointerdown", close);
    document.addEventListener("keydown", key);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("pointerdown", close);
      document.removeEventListener("keydown", key);
    };
  }, [quickQuestionsOpen]);

  const refreshScope = useCallback(async () => {
    const [nextSettings, nextCredentials, catalogHealth] = await Promise.all([
      getAgentSettings(),
      getAgentCredentials(),
      getProductCatalogHealth().catch(() => null),
    ]);
    setSettings(nextSettings);
    setCredentials(nextCredentials);
    setProductSourceName(catalogHealth?.source.name || null);
  }, []);

  const resetNewSession = useCallback(() => {
    sessionRequest.current += 1;
    traceRequest.current += 1;
    localStorage.removeItem(AGENT_DEBUG_SESSION_STORAGE_KEY);
    selectedSessionRef.current = null;
    selectedRunRef.current = null;
    setSelectedSession(null);
    setSelectedRun(null);
    setHistory(null);
    setRuns([]);
    setTrace(null);
    setSelectedStep(null);
    setRunSummaryOpen(false);
    setInput("");
    setSelectedLinkedItem(null);
    setItemQuery("");
    setItemOptions([]);
    setSelectedSource(null);
    setSourceQuery("");
    setSourceOptions([]);
    window.history.replaceState(null, "", "/admin/agent/debug");
  }, []);

  const selectSession = useCallback(
    (
      sessionId: string,
      runId: number | null = null,
      preserveContent = false,
    ) => {
      sessionRequest.current += 1;
      traceRequest.current += 1;
      localStorage.setItem(AGENT_DEBUG_SESSION_STORAGE_KEY, sessionId);
      selectedSessionRef.current = sessionId;
      selectedRunRef.current = runId;
      startTransition(() => {
        setSelectedSession(sessionId);
        setSelectedRun(runId);
        setSelectedStep(null);
        setRunSummaryOpen(false);
        if (!preserveContent) {
          setHistory(null);
          setRuns([]);
        }
        setTrace(null);
        setSelectedSource(null);
        setHistoryState("loading");
        setTraceState("initial");
      });
      window.history.replaceState(
        null,
        "",
        `/admin/agent/debug?session_id=${encodeURIComponent(sessionId)}${runId ? `&run_id=${runId}` : ""}`,
      );
    },
    [],
  );

  const refreshSessions = useCallback(
    async (nextPage = 1, search = appliedQuery, append = false) => {
      const identity = ++sessionsRequest.current;
      setSessionState((current) =>
        current === "ready" || current === "stale" ? "refreshing" : "loading",
      );
      try {
        const result = await listAgentDebugSessions({
          page: nextPage,
          page_size: 30,
          query: search,
          archived: showArchived,
        });
        if (identity !== sessionsRequest.current) return;
        setSessions((current) =>
          append
            ? appendUniquePage(current, result.items, (item) => item.session_id)
            : result.items,
        );
        setSessionTotal(result.total);
        setSessionPage(result.page);
        setSessionState(result.items.length || append ? "ready" : "empty");
        setError(null);
        if (!selectedSessionRef.current && result.items[0] && !showArchived)
          selectSession(result.items[0].session_id);
      } catch (cause) {
        if (identity !== sessionsRequest.current) return;
        setSessionState(sessionsRef.current.length ? "stale" : "failed");
        setError(getApiErrorMessage(cause, "调试会话暂时无法加载"));
      }
    },
    [appliedQuery, selectSession, showArchived],
  );

  const loadTrace = useCallback(async (runId: number, preserve = false) => {
    const identity = ++traceRequest.current;
    if (!preserve) setTrace(null);
    setTraceState((current) =>
      preserve && current === "ready" ? "refreshing" : "loading",
    );
    try {
      const next = await getAgentDebugTrace(runId);
      if (identity !== traceRequest.current || selectedRunRef.current !== runId)
        return;
      setTrace(next);
      setTraceState(next.trace.length ? "ready" : "empty");
      setError(null);
    } catch (cause) {
      if (identity !== traceRequest.current) return;
      setTraceState(traceRef.current ? "stale" : "failed");
      setError(getApiErrorMessage(cause, "执行追踪暂时无法加载"));
    }
  }, []);

  const loadSession = useCallback(
    async (
      sessionId: string,
      preserve = false,
      { preferredRunId }: LoadSessionOptions = {},
    ) => {
      const identity = ++sessionRequest.current;
      if (!preserve) {
        setHistory(null);
        setRuns([]);
      }
      setHistoryState((current) =>
        preserve && current === "ready" ? "refreshing" : "loading",
      );
      try {
        // Resolve the session before loading dependent Runs. A locally saved
        // Session may have been removed by an administrator history cleanup;
        // do not issue a dependent Runs request before authoritative detail exists.
        const nextHistory = await getAgentDebugSession(sessionId);
        const nextRuns = await getAgentDebugRuns(sessionId, {
          page: 1,
          page_size: 50,
        });
        if (
          identity !== sessionRequest.current ||
          selectedSessionRef.current !== sessionId
        )
          return;
        setHistory(nextHistory);
        setRuns(nextRuns.items);
        setRunTotal(nextRuns.total);
        setSelectedLinkedItem(nextHistory.linked_item || null);
        setSelectedSource(nextHistory.source_conversation || null);
        setHistoryState(
          nextHistory.messages.length || nextRuns.items.length
            ? "ready"
            : "empty",
        );
        setError(null);
        const requested = preferredRunId ?? selectedRunRef.current;
        const hasRequestedRun =
          requested != null &&
          nextRuns.items.some((item) => item.run_id === requested);
        const nextRunId = hasRequestedRun
          ? requested
          : nextRuns.items[0]?.run_id || null;
        if (nextRunId) {
          selectedRunRef.current = nextRunId;
          setSelectedRun(nextRunId);
          window.history.replaceState(
            null,
            "",
            `/admin/agent/debug?session_id=${encodeURIComponent(sessionId)}&run_id=${nextRunId}`,
          );
          void loadTrace(
            nextRunId,
            preserve && traceRef.current?.run.id === nextRunId,
          );
        } else {
          setSelectedRun(null);
          setTrace(null);
          setTraceState("empty");
        }
      } catch (cause) {
        if (identity !== sessionRequest.current) return;
        if (isDebugSessionNotFound(cause)) {
          resetNewSession();
          void refreshSessions(1, "");
        } else {
          setHistoryState(historyRef.current ? "stale" : "failed");
          setError(getApiErrorMessage(cause, "调试会话暂时无法加载"));
        }
      }
    },
    [loadTrace, refreshSessions, resetNewSession],
  );

  const waitForRunInSession = useCallback(async (sessionId: string, runId: number) => {
    const deadline = Date.now() + 15_000;
    const pageSize = 50;
    while (Date.now() < deadline) {
      try {
        const page = await getAgentDebugRuns(sessionId, {
          page: 1,
          page_size: pageSize,
        });
        if (page.items.some((run) => run.run_id === runId)) return true;
      } catch {
        // ignore transient fetch errors and retry until timeout
      }
      await sleep(700);
    }
    return false;
  }, []);

  const selectRun = useCallback(
    (runId: number) => {
      selectedRunRef.current = runId;
      traceRequest.current += 1;
      startTransition(() => {
        setSelectedRun(runId);
        setRunSummaryOpen(false);
        setSelectedStep(null);
        setTrace(null);
        setTraceState("loading");
        setTraceVisible(120);
      });
      if (selectedSessionRef.current)
        window.history.replaceState(
          null,
          "",
          `/admin/agent/debug?session_id=${encodeURIComponent(selectedSessionRef.current)}&run_id=${runId}`,
        );
      void loadTrace(runId);
    },
    [loadTrace],
  );

  useEffect(() => {
    void runAfterAuthHydration(authReady, refreshScope).catch((cause) =>
      setError(getApiErrorMessage(cause, "当前用户状态暂时无法加载")),
    );
  }, [authReady, refreshScope]);
  useEffect(() => {
    void runAfterAuthHydration(authReady, () =>
      refreshSessions(1, appliedQuery),
    );
  }, [appliedQuery, authReady, refreshSessions, showArchived]);
  useEffect(() => {
    if (selectedSession)
      void runAfterAuthHydration(authReady, () => loadSession(selectedSession));
  }, [authReady, loadSession, selectedSession]);

  useEffect(() => {
    if (!authReady || !selectedSession) return;
    let active = true;
    let timer: number | undefined;
    let attempt = 0;
    const schedule = (delay: number) => {
      if (active) timer = window.setTimeout(() => void poll(), delay);
    };
    const poll = async () => {
      if (!active || selectedSessionRef.current !== selectedSession) return;
      const hiddenDelay = getDebugPollDelay({
        hidden: document.hidden,
        inProgress: true,
        attempt,
      });
      if (document.hidden && hiddenDelay != null) return schedule(hiddenDelay);
      try {
        const page = await getAgentDebugRuns(selectedSession, {
          page: 1,
          page_size: 50,
        });
        if (!active || selectedSessionRef.current !== selectedSession) return;
        setRuns((currentRuns) =>
          mergeLatestPage(currentRuns, page.items, (item) => item.run_id),
        );
        setRunTotal(page.total);
        setHistoryState("ready");
        const currentRun = page.items.find(
          (item) => item.run_id === selectedRunRef.current,
        );
        const inProgress = page.items.some((item) =>
          isRunningStatus(item.status),
        );
        if (currentRun && selectedRunRef.current)
          void loadTrace(selectedRunRef.current, true);
        if (inProgress) {
          const delay = getDebugPollDelay({
            hidden: false,
            inProgress,
            attempt,
          });
          attempt += 1;
          if (delay != null) schedule(delay);
        } else attempt = 0;
      } catch {
        if (active) {
          setHistoryState("stale");
          const delay = getDebugPollDelay({
            hidden: false,
            inProgress: true,
            attempt,
            failed: true,
          });
          attempt += 1;
          if (delay != null) schedule(delay);
        }
      }
    };
    const onVisibility = () => {
      if (!document.hidden) {
        attempt = 0;
        if (timer) window.clearTimeout(timer);
        schedule(400);
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    schedule(1_500);
    return () => {
      active = false;
      if (timer) window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [authReady, loadTrace, selectedSession]);

  useEffect(() => {
    const viewport = messageViewport.current;
    if (viewport && nearBottom.current)
      viewport.scrollTop = viewport.scrollHeight;
  }, [history, runs, running]);

  const send = useCallback(async () => {
    const content = input.trim();
    if (!content || running || submittingRef.current) return;
    submittingRef.current = true;
    setRunning(true);
    setHistoryState("running");
    setError(null);
    setNotice("问题已提交，正在生成回答。");
    try {
      const result = await runAgentDebug({
        session_id: selectedSession || undefined,
        message: content,
        item_id: selectedLinkedItem?.item_id,
        source_conversation_id: selectedSource?.id,
        request_id: crypto.randomUUID(),
      });
      if (!result.run_id)
        throw new Error(
          result.status === "in_progress"
            ? "当前会话已有运行中的任务"
            : "调试运行未创建",
        );
      const reloadCurrentSession = result.session_id === selectedSession;
      setInput("");
      selectSession(result.session_id, result.run_id);
      await Promise.all([
        reloadCurrentSession
          ? loadSession(result.session_id)
          : Promise.resolve(),
        refreshSessions(1, ""),
      ]);
      setNotice(
        result.status === "generated"
          ? "回答已生成。"
          : "运行已记录，请查看执行追踪。",
      );
    } catch (cause) {
      setHistoryState(history ? "partial" : "failed");
      setError(getApiErrorMessage(cause, "本次问题未能完成，输入内容已保留"));
    } finally {
      submittingRef.current = false;
      setRunning(false);
    }
  }, [
    history,
    input,
    loadSession,
    refreshSessions,
    running,
    selectSession,
    selectedLinkedItem?.item_id,
    selectedSource?.id,
    selectedSession,
  ]);

  const rerun = useCallback(
    async (run: DebugRunHistory) => {
      if (rerunBusyRef.current) return;
      rerunBusyRef.current = true;
      setRerunBusy(true);
      setError(null);
      setNotice(`正在基于 Run #${run.run_id} 创建新的运行。`);
      try {
        const result = await rerunAgentDebugRun(
          run.run_id,
          crypto.randomUUID(),
        );
        if (!result.run_id) throw new Error("重新运行未创建新的 Run");
        // Keep the failed Run visible until the replacement Run is queryable.
        // Clearing first races the selection effect with persistence and leaves
        // the three-column workspace in an empty projection until a refresh.
        selectSession(result.session_id, result.run_id, true);
        const runVisible = await waitForRunInSession(
          result.session_id,
          result.run_id,
        );
        if (!runVisible)
          throw new Error("新 Run 已创建，但列表同步超时，请稍后重试");
        await Promise.all([
          loadSession(result.session_id, true, {
            preferredRunId: result.run_id,
          }),
          refreshSessions(1, ""),
        ]);
        setNotice(
          `已用 Run #${result.run_id} 更新本次对话；原 Run #${run.run_id} 仍保留在执行追踪中。`,
        );
      } catch (cause) {
        setError(getApiErrorMessage(cause, "重新运行未完成"));
      } finally {
        rerunBusyRef.current = false;
        setRerunBusy(false);
      }
    },
    [loadSession, refreshSessions, selectSession, waitForRunInSession],
  );

  const renameSession = async (item: DebugSessionListItem) => {
    setOpenSessionMenu(null);
    const next = window
      .prompt("输入新的会话名称（最多 80 个字符）", item.title)
      ?.trim();
    if (!next || next === item.title) return;
    try {
      await renameAgentDebugSession(item.session_id, next);
      setSessions((current) =>
        current.map((row) =>
          row.session_id === item.session_id ? { ...row, title: next } : row,
        ),
      );
      setNotice("会话名称已更新。");
    } catch (cause) {
      setError(getApiErrorMessage(cause, "会话重命名失败"));
    }
  };

  const archiveSession = async (item: DebugSessionListItem) => {
    setOpenSessionMenu(null);
    if (
      !window.confirm(
        `归档“${item.title}”？审计历史会保留，可在“已归档”中查看。`,
      )
    )
      return;
    try {
      await archiveAgentDebugSession(item.session_id);
      if (selectedSession === item.session_id) resetNewSession();
      await refreshSessions(1, appliedQuery);
      setNotice("会话已归档，审计历史未删除。");
    } catch (cause) {
      setError(getApiErrorMessage(cause, "会话归档失败"));
    }
  };

  const searchLinkedItems = async () => {
    if (itemBusy) return;
    setItemBusy(true);
    setError(null);
    try {
      const result = await searchAgentDebugItems(itemQuery.trim(), 20);
      setItemOptions(result.items);
    } catch (cause) {
      setError(getApiErrorMessage(cause, "闲鱼商品搜索失败"));
    } finally {
      setItemBusy(false);
    }
  };

  const searchSourceConversations = async () => {
    if (sourceBusy) return;
    setSourceBusy(true);
    setError(null);
    try {
      const result = await searchAgentDebugSourceConversations(sourceQuery.trim(), 30);
      setSourceOptions(result.items);
    } catch (cause) {
      setError(getApiErrorMessage(cause, "历史会话搜索失败"));
    } finally {
      setSourceBusy(false);
    }
  };

  const chooseSourceConversation = (source: DebugSourceConversation | null) => {
    if (selectedSession) return;
    setSourcePopoverOpen(false);
    setSelectedSource(source);
    if (source?.linked_item) setSelectedLinkedItem(source.linked_item);
    setNotice(source ? `已导入“${source.buyer_name}”的真实历史，会在上下文中与本 Session 消息合并。` : "新 Session 将不导入历史会话。");
  };

  const chooseLinkedItem = async (item: DebugLinkedItem | null) => {
    setItemPopoverOpen(false);
    if (!selectedSession) {
      setSelectedLinkedItem(item);
      return;
    }
    setItemBusy(true);
    setError(null);
    try {
      const result = await updateAgentDebugSessionLinkedItem(
        selectedSession,
        item?.item_id || null,
      );
      setSelectedLinkedItem(result.linked_item);
      await loadSession(selectedSession, true);
      await refreshSessions(1, appliedQuery);
      setNotice(result.linked_item ? "已关联商品。" : "已解除商品关联。");
    } catch (cause) {
      setError(getApiErrorMessage(cause, "Session 商品关联更新失败"));
    } finally {
      setItemBusy(false);
    }
  };

  const current = useMemo(
    () => runs.find((item) => item.run_id === selectedRun) || null,
    [runs, selectedRun],
  );
  const visibleMessages = useMemo(
    () => collapseSupersededRunMessages(history?.messages || [], runs),
    [history?.messages, runs],
  );
  const visibleTrace = useMemo(
    () => visibleSegment(trace?.trace || [], traceVisible),
    [trace?.trace, traceVisible],
  );
  const activeCredential = credentials.find((item) => item.active);
  const currentError = current
    ? presentAgentError(current.error_code, current.error)
    : null;
  const updateLayout = (next: Partial<AgentDebugLayoutPreference>) =>
    setLayout((currentLayout) => ({ ...currentLayout, ...next }));

  const gridColumns = `${layout.leftCollapsed ? 0 : layout.leftWidth}px ${layout.leftCollapsed ? 0 : 7}px minmax(460px,1fr) ${layout.rightCollapsed ? 0 : 7}px ${layout.rightCollapsed ? 0 : layout.rightWidth}px`;

  return (
    <AgentPageShell workspace>
      <div className="flex h-full min-h-0 flex-col gap-2 p-2">
        <header className="flex shrink-0 items-end justify-between gap-5 border-b border-slate-200 px-1 pb-2 dark:border-slate-800">
          <div className="min-w-0">
            <nav
              className="mb-0.5 flex items-center gap-1 text-[11px] font-medium text-slate-500 dark:text-slate-400"
              aria-label="面包屑"
            >
              <span>Agent 管理</span>
              <ChevronRight size={11} aria-hidden="true" />
              <span
                className="text-emerald-700 dark:text-emerald-300"
                aria-current="page"
              >
                Agent 调试
              </span>
            </nav>
            <div className="flex items-center gap-2">
              <span className="rounded-[6px] bg-slate-900 px-2 py-1 text-[11px] font-semibold text-white dark:bg-slate-100 dark:text-slate-900">
                DEBUG
              </span>
              <h1 className="truncate text-xl font-semibold tracking-tight">
                Agent 调试
              </h1>
            </div>
          </div>
          <section
            className="flex min-w-0 flex-1 flex-nowrap items-center justify-end gap-3 overflow-hidden"
            aria-label="调试运行状态"
          >
            <HeaderFact
              label="自动触发"
              value={settings?.enabled ? "已开启" : "已关闭"}
              tone={settings?.enabled ? "warning" : "normal"}
            />
            <HeaderFact label="调试运行" value="可用" tone="success" />
            <HeaderFact
              label="模型"
              value={`${settings?.provider_preset === "deepseek_official" ? "DeepSeek" : settings?.provider_preset || "未配置"} / ${settings?.default_model || "未配置"}`}
            />
            <HeaderFact
              label="凭据"
              value={
                activeCredential
                  ? activeCredential.last_test_status === "healthy"
                    ? "健康"
                    : "已激活"
                  : "未配置"
              }
              tone={activeCredential ? "success" : "warning"}
            />
            <HeaderFact
              label="商品源"
              value={
                productSourceName ||
                (settings?.active_product_source_id ? "已配置" : "未配置")
              }
            />
            <HeaderFact
              label="工具"
              value={String(settings?.allowed_tools?.length || 0)}
            />
            <HeaderFact label="销售/价格策略" value="服务端校验" />
            {selectedSession && (
              <HeaderFact label="Session" value={selectedSession.slice(0, 8)} />
            )}{" "}
            {current && (
              <HeaderFact
                label="Run"
                value={`#${current.run_id} ${statusLabel(current.status)}`}
              />
            )}
          </section>
        </header>

        {error && <SafeErrorPanel title="操作未完成" detail={error} code="agent_debug_request_failed" />}
        <AgentFeedbackNotice message={sessionState === "stale" ? "Session 刷新失败，继续显示上次数据。" : null} type="warning" />
        <AgentFeedbackNotice message={traceState === "stale" ? "执行轨迹刷新失败，继续显示上次成功数据。" : null} type="warning" />
        <AgentFeedbackNotice message={notice} />

        <div
          className="agent-workspace-grid"
          style={{ gridTemplateColumns: gridColumns }}
        >
          <aside
            className={`agent-panel grid grid-rows-[auto_minmax(160px,1fr)] ${layout.leftCollapsed ? "invisible" : ""}`}
            aria-label="Session 导航"
          >
            <div className="agent-panel-header p-2">
              <div className="flex items-center gap-1.5">
                <div className="relative min-w-0 flex-1">
                  <Search
                    className="absolute left-2.5 top-2.5 text-slate-400"
                    size={15}
                  />
                  <label
                    className="sr-only"
                    htmlFor="agent-debug-session-search"
                  >
                    搜索 Session
                  </label>
                  <input
                    id="agent-debug-session-search"
                    name="agent-debug-session-search"
                    className={`${agentFieldClass} mt-0 py-1.5 pl-8 text-xs`}
                    value={query}
                    placeholder="搜索 Session"
                    onChange={(event) => setQuery(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") setAppliedQuery(query.trim());
                    }}
                  />
                </div>
                <button
                  type="button"
                  className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-emerald-700 text-white hover:bg-emerald-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500"
                  onClick={resetNewSession}
                  aria-label="新建 Session"
                  title="新建 Session"
                >
                  <Plus size={15} />
                </button>
                <button
                  type="button"
                  className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-slate-300 text-slate-600 hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 dark:border-slate-700 dark:text-slate-300"
                  onClick={() => updateLayout({ leftCollapsed: true })}
                  aria-label="折叠会话导航"
                  title="折叠会话导航"
                >
                  <PanelLeftClose size={15} />
                </button>
              </div>
              <div className="mt-2 flex items-center justify-between">
                <button
                  type="button"
                  className="text-xs font-semibold text-emerald-700 dark:text-emerald-300"
                  onClick={() => setAppliedQuery(query.trim())}
                >
                  搜索
                </button>
                <button
                  type="button"
                  className={`text-xs ${showArchived ? "font-semibold text-amber-700 dark:text-amber-300" : "text-slate-500 dark:text-slate-400"}`}
                  onClick={() => {
                    resetNewSession();
                    setShowArchived((value) => !value);
                  }}
                >
                  {showArchived ? "返回活跃" : "查看已归档"}
                </button>
              </div>
            </div>
            <div className="min-h-0 overflow-y-auto" aria-label="Session 列表">
              {sessions.map((item) => (
                <div
                  key={item.session_id}
                  className={`group border-b border-slate-100 dark:border-slate-800 ${item.session_id === selectedSession ? "bg-[var(--agent-selected)]" : "hover:bg-[var(--agent-hover)]"}`}
                >
                  <div className="flex items-start">
                    <button
                      type="button"
                      className="min-w-0 flex-1 px-3 py-2.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-emerald-500"
                      onClick={() => selectSession(item.session_id)}
                    >
                      <span className="flex items-start justify-between gap-2">
                        <strong className="line-clamp-1 text-[13px]">
                          {item.title}
                        </strong>
                        <span
                          className={`shrink-0 text-[11px] ${isFailedStatus(item.last_run_status) ? "text-rose-600 dark:text-rose-300" : "text-slate-500 dark:text-slate-400"}`}
                        >
                          {statusLabel(item.last_run_status)}
                        </span>
                      </span>
                      <span className="mt-1 line-clamp-1 block text-xs text-slate-500 dark:text-slate-400">
                        {item.last_message_preview}
                      </span>
                      <span className="mt-1.5 flex gap-3 text-[11px] text-slate-400">
                        <span>{date(item.last_active_at)}</span>
                        <span>{item.run_count} Run</span>
                        {isFailedStatus(item.last_run_status) && (
                          <span>最近失败</span>
                        )}
                      </span>
                    </button>
                    <div className="relative mr-1 mt-1" data-session-menu-root>
                      <button
                        type="button"
                        className="rounded-[6px] p-1.5 text-slate-400 opacity-0 hover:bg-slate-100 group-hover:opacity-100 focus:opacity-100 dark:hover:bg-slate-800"
                        aria-label={`管理 Session ${item.title}`}
                        aria-expanded={openSessionMenu === item.session_id}
                        title="Session 操作"
                        onClick={() =>
                          setOpenSessionMenu((current) =>
                            current === item.session_id
                              ? null
                              : item.session_id,
                          )
                        }
                      >
                        <MoreHorizontal size={16} />
                      </button>
                      {openSessionMenu === item.session_id && (
                        <div className="absolute right-0 z-20 w-28 rounded-[7px] border border-slate-200 bg-white p-1 text-xs shadow-lg dark:border-slate-700 dark:bg-slate-900">
                          <button
                            type="button"
                            className="flex w-full items-center gap-2 rounded px-2 py-1.5 hover:bg-slate-100 dark:hover:bg-slate-800"
                            onClick={() => void renameSession(item)}
                          >
                            <Pencil size={13} />
                            重命名
                          </button>
                          {!item.archived && (
                            <button
                              type="button"
                              className="flex w-full items-center gap-2 rounded px-2 py-1.5 hover:bg-slate-100 dark:hover:bg-slate-800"
                              onClick={() => void archiveSession(item)}
                            >
                              <Archive size={13} />
                              归档
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              ))}
              {sessionState === "loading" && (
                <p
                  className="p-4 text-center text-xs text-slate-500"
                  role="status"
                >
                  正在加载 Session…
                </p>
              )}
              {sessionState === "empty" && (
                <div className="p-3">
                  <CompactEmpty
                    title={showArchived ? "没有已归档 Session" : "暂无 Session"}
                    description={
                      showArchived
                        ? "归档会话会保留完整审计历史。"
                        : "从中间输入问题开始一次隔离调试。"
                    }
                  />
                </div>
              )}
              {sessionTotal > sessions.length && (
                <button
                  type="button"
                  className="w-full p-2 text-xs font-semibold text-emerald-700 dark:text-emerald-300"
                  onClick={() =>
                    void refreshSessions(sessionPage + 1, appliedQuery, true)
                  }
                >
                  加载更多 Session <ChevronDown className="inline" size={13} />
                </button>
              )}
            </div>
          </aside>

          {layout.leftCollapsed ? (
            <div />
          ) : (
            <PanelSeparator
              side="left"
              value={layout.leftWidth}
              onChange={(value) => updateLayout({ leftWidth: value })}
              onReset={() =>
                updateLayout({
                  leftWidth: DEFAULT_AGENT_DEBUG_LAYOUT.leftWidth,
                })
              }
            />
          )}

          <main
            className="agent-panel flex min-h-0 flex-col"
            aria-label="对话工作区"
          >
            <div className="agent-panel-header flex shrink-0 items-center justify-between gap-3 px-4 py-2">
              <div className="flex min-w-0 items-center gap-2">
                {layout.leftCollapsed && (
                  <button
                    type="button"
                    className="rounded-md p-1.5 text-slate-600 hover:bg-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 dark:text-slate-300 dark:hover:bg-slate-800"
                    onClick={() => updateLayout({ leftCollapsed: false })}
                    aria-label="展开会话导航"
                    title="展开会话导航"
                  >
                    <ChevronRight size={16} />
                  </button>
                )}
                <h2 className="truncate text-[15px] font-semibold">
                  {sessions.find((item) => item.session_id === selectedSession)
                    ?.title || "新调试会话"}
                </h2>
              </div>
              <div className="flex shrink-0 items-center gap-2">
                {current && <AgentStatusTag value={current.status} />}{" "}
                {layout.rightCollapsed && (
                  <button
                    type="button"
                    className="rounded-md p-1.5 text-slate-600 hover:bg-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 dark:text-slate-300 dark:hover:bg-slate-800"
                    onClick={() => updateLayout({ rightCollapsed: false })}
                    aria-label="展开执行追踪"
                    aria-expanded={false}
                    title="展开执行追踪"
                  >
                    <PanelLeftClose className="rotate-180" size={16} />
                  </button>
                )}
              </div>
            </div>
            <div
              ref={messageViewport}
              onScroll={(event) => {
                const element = event.currentTarget;
                nearBottom.current =
                  element.scrollHeight -
                    element.scrollTop -
                    element.clientHeight <
                  72;
              }}
              className="min-h-0 flex-1 overflow-y-auto bg-[var(--agent-page)] px-5 py-4"
              aria-label="会话消息区域"
            >
              {visibleMessages.map((message) => (
                <article
                  key={message.id}
                  className={`group mb-5 flex ${message.role === "user" ? "justify-end" : "justify-start"}`}
                >
                  <div
                    className={`max-w-[78%] ${message.role === "user" ? "border-r-2 border-emerald-500 pr-3 text-right" : "border-l-2 border-slate-300 pl-3 dark:border-slate-600"}`}
                  >
                    <div className="flex items-center gap-2 text-[11px] text-slate-500 dark:text-slate-400">
                      <span className="font-semibold">
                        {message.role === "user" ? "你" : "Agent"}
                      </span>
                      <span>{date(message.created_at)}</span>
                      {message.agent_run_id && (
                        <span>Run #{message.agent_run_id}</span>
                      )}
                    </div>
                    {message.role === "assistant" && message.reply_group ? (
                      <div className="mt-2 space-y-1.5" aria-label={`Agent 回复组，共 ${message.reply_group.segment_count} 条短消息`}>
                        {message.reply_group.segments.map((segment,index)=><p key={`${message.reply_group!.reply_group_id}:${index}`} className="w-fit max-w-full whitespace-pre-wrap break-words rounded-2xl rounded-bl-md bg-white px-3 py-2 text-sm leading-6 text-slate-900 shadow-sm ring-1 ring-slate-200 dark:bg-slate-900 dark:text-slate-100 dark:ring-slate-700">{normalizeChatPlainText(segment)}</p>)}
                      </div>
                    ) : <p className="mt-1 whitespace-pre-wrap break-words text-sm leading-7 text-slate-900 dark:text-slate-100">{normalizeChatPlainText(message.content)}</p>}
                    <div
                      className={`mt-1 flex gap-2 opacity-0 group-hover:opacity-100 focus-within:opacity-100 ${message.role === "user" ? "justify-end" : ""}`}
                    >
                      <button
                        type="button"
                        className="inline-flex items-center gap-1 text-[11px] text-slate-500 hover:text-emerald-700 dark:text-slate-400 dark:hover:text-emerald-300"
                        onClick={() =>
                          void copyToClipboard(
                            normalizeChatPlainText(message.content),
                          )
                        }
                        aria-label={`复制${message.role === "user" ? "问题" : "回答"}`}
                      >
                        <Clipboard size={12} />
                        复制
                      </button>
                      {message.agent_run_id && (
                        <button
                          type="button"
                          className="text-[11px] font-semibold text-emerald-700 dark:text-emerald-300"
                          onClick={() => selectRun(message.agent_run_id!)}
                        >
                          查看执行追踪
                        </button>
                      )}
                    </div>
                  </div>
                </article>
              ))}
              {current && isRunningStatus(current.status) && (
                <div className="flex items-center gap-3 border-l-2 border-sky-500 px-3 py-4 text-sm text-sky-800 dark:text-sky-200">
                  <Loader2 className="animate-spin" size={16} />
                  <div>
                    <p className="font-semibold">正在生成回答</p>
                    <p className="mt-1 text-xs opacity-80">
                      已保留当前内容，完成后会自动更新。
                    </p>
                  </div>
                </div>
              )}
              {current &&
                isFailedStatus(current.status) &&
                !current.final_reply && (
                  <RunFailure
                    run={current}
                    blockedCandidate={blockedCandidateFromTrace(trace?.trace || [])}
                    failureReason={preferredFailureStep(trace?.trace || [])?.summary}
                    busy={rerunBusy}
                    onRerun={() => void rerun(current)}
                    onNavigate={navigate}
                    onOpenFailure={
                      trace?.trace.some((step) => step.status === "failed")
                        ? () =>
                            setSelectedStep(preferredFailureStep(trace.trace))
                        : undefined
                    }
                  />
                )}{" "}
              {!history && historyState !== "loading" && (
                <div className="flex h-full min-h-[200px] items-center justify-center">
                  <div className="max-w-md text-center">
                    <Sparkles className="mx-auto text-emerald-600" size={24} />
                    <h3 className="mt-3 font-semibold">开始一次隔离问答</h3>
                    <p className="mt-1 text-sm leading-6 text-slate-500 dark:text-slate-400">
                      新建或选择
                      Session，在下方输入问题。最终回答显示在这里，模型、工具与校验显示在右侧。
                    </p>
                  </div>
                </div>
              )}
              {historyState === "loading" && (
                <div className="space-y-4" aria-hidden="true">
                  <div className="h-16 w-2/3 animate-pulse rounded-[7px] bg-slate-200 dark:bg-slate-800" />
                  <div className="ml-auto h-12 w-1/2 animate-pulse rounded-[7px] bg-slate-200 dark:bg-slate-800" />
                </div>
              )}
            </div>
            <div className="shrink-0 border-t border-slate-200 bg-[var(--agent-raised)] p-3 dark:border-slate-800">
              <div className="mb-2 flex items-center justify-between gap-4">
                <div className="flex min-w-0 items-center gap-2">
                  <div className="relative" data-quick-question-root>
                    <button
                      type="button"
                      className="inline-flex h-8 items-center gap-1 rounded-md px-2 text-xs font-semibold text-slate-600 hover:bg-slate-100 hover:text-emerald-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 dark:text-slate-300 dark:hover:bg-slate-800"
                      aria-expanded={quickQuestionsOpen}
                      onClick={() => setQuickQuestionsOpen((value) => !value)}
                    >
                      测试用例 <ChevronDown size={13} />
                    </button>
                    {quickQuestionsOpen && (
                      <div className="absolute bottom-10 left-0 z-30 w-72 rounded-[7px] border border-slate-200 bg-white p-2 shadow-xl dark:border-slate-700 dark:bg-slate-900">
                        {(selectedLinkedItem
                          ? linkedBuyerQuestions
                          : unlinkedBuyerQuestions
                        ).map(([group, questions]) => (
                          <section key={group} className="not-last:mb-2">
                            <h3 className="px-2 py-1 text-[11px] font-bold text-slate-500">
                              {group}
                            </h3>
                            {questions.map((question) => (
                              <button
                                type="button"
                                key={question}
                                className="block w-full rounded px-2 py-1.5 text-left text-xs hover:bg-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 dark:hover:bg-slate-800"
                                onClick={() => {
                                  setInput(question);
                                  setQuickQuestionsOpen(false);
                                  textareaRef.current?.focus();
                                }}
                              >
                                {question}
                              </button>
                            ))}
                          </section>
                        ))}
                      </div>
                    )}
                  </div>
                  <div className="relative" data-source-popover-root>
                    <button
                      type="button"
                      className={`inline-flex h-8 w-44 items-center justify-center gap-1.5 rounded-md px-2 text-xs font-semibold focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 ${selectedSource ? "bg-sky-100 text-sky-800 hover:bg-sky-200" : "bg-slate-100 text-slate-700 hover:bg-slate-200"}`}
                      aria-expanded={sourcePopoverOpen}
                      onClick={() => {
                        setSourcePopoverOpen((value) => !value);
                        if (!sourceOptions.length && !selectedSession) void searchSourceConversations();
                      }}
                      title={selectedSource ? `已导入 ${selectedSource.buyer_name} 的真实历史` : "为新 Session 导入已同步的真实聊天历史"}
                    >
                      <MessageSquareText size={14} />
                      <span className="block max-w-[12em] truncate">
                        {selectedSource?.buyer_name || "导入真实会话"}
                      </span>
                    </button>
                    {sourcePopoverOpen && (
                      <div className="absolute bottom-10 left-0 z-30 w-[420px] rounded-[10px] border border-slate-200 bg-white p-3 shadow-xl dark:border-slate-700 dark:bg-slate-900">
                        <div className="flex items-start justify-between gap-3">
                          <div>
                            <p className="text-xs font-semibold">真实聊天上下文</p>
                            <p className="mt-1 text-[11px] leading-5 text-slate-500">按买家、商品或聊天内容选择；系统会合并历史与本 Session 消息，不会发送任何内容。</p>
                          </div>
                          {selectedSession && <span className="shrink-0 rounded bg-slate-100 px-2 py-1 text-[10px] font-semibold text-slate-500">创建后锁定</span>}
                        </div>
                        {!selectedSession && (
                          <div className="mt-3 flex gap-2">
                            <label className="sr-only" htmlFor="agent-debug-source-search">搜索真实聊天</label>
                            <input
                              id="agent-debug-source-search"
                              className={`${agentFieldClass} mt-0 py-2 text-xs`}
                              value={sourceQuery}
                              placeholder="买家昵称、商品或消息内容"
                              onChange={(event) => setSourceQuery(event.target.value)}
                              onKeyDown={(event) => { if (event.key === "Enter") void searchSourceConversations(); }}
                            />
                            <button type="button" className={agentSecondaryButtonClass} disabled={sourceBusy} onClick={() => void searchSourceConversations()}>
                              {sourceBusy ? <Loader2 className="animate-spin" size={14} /> : <Search size={14} />}
                              搜索
                            </button>
                          </div>
                        )}
                        <div className="mt-2 max-h-72 space-y-1 overflow-y-auto">
                          {!selectedSession && (
                            <button type="button" className="w-full rounded-md px-2 py-2 text-left text-xs hover:bg-slate-100 dark:hover:bg-slate-800" onClick={() => chooseSourceConversation(null)}>
                              不导入历史，创建空白 Session
                            </button>
                          )}
                          {(selectedSession && selectedSource ? [selectedSource] : sourceOptions).map((source) => (
                            <button
                              type="button"
                              key={source.id}
                              disabled={Boolean(selectedSession)}
                              className={`w-full rounded-lg border px-3 py-2.5 text-left transition ${selectedSource?.id === source.id ? "border-sky-300 bg-sky-50 dark:border-sky-800 dark:bg-sky-950/20" : "border-transparent hover:border-slate-200 hover:bg-slate-50 dark:hover:border-slate-700 dark:hover:bg-slate-800"}`}
                              onClick={() => chooseSourceConversation(source)}
                            >
                              <span className="flex items-center justify-between gap-3">
                                <strong className="truncate text-xs text-slate-900 dark:text-slate-100">{source.buyer_name}</strong>
                                <span className="shrink-0 text-[10px] text-slate-400">{source.message_count} 条消息</span>
                              </span>
                              <span className="mt-1 block truncate text-[11px] text-slate-600 dark:text-slate-300">{source.item_title || "未关联商品"} · {source.account_name}</span>
                              <span className="mt-1 block truncate text-[11px] text-slate-400">{source.last_message_preview || "暂无消息摘要"}</span>
                            </button>
                          ))}
                          {!sourceBusy && !selectedSession && sourceOptions.length === 0 && <p className="px-2 py-4 text-center text-xs text-slate-400">暂无已同步会话，可先到“会话与策略”执行同步。</p>}
                        </div>
                      </div>
                    )}
                  </div>
                  <div className="relative" data-item-popover-root>
                    <button
                      type="button"
                      className={`inline-flex h-8 w-44 items-center justify-center gap-1.5 rounded-md px-2 text-xs font-semibold focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 ${selectedLinkedItem ? "bg-emerald-100 text-emerald-800 hover:bg-emerald-200" : "bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-200 hover:bg-rose-100"}`}
                      aria-expanded={itemPopoverOpen}
                      onClick={() => {
                        setItemPopoverOpen((value) => !value);
                        if (!itemOptions.length) void searchLinkedItems();
                      }}
                      title={
                        selectedLinkedItem?.title ||
                        "为当前 Session 关联一个商品"
                      }
                    >
                      <Link2 size={14} />
                      <span className="block max-w-[12em] truncate">
                        {selectedLinkedItem?.title || "关联商品"}
                      </span>
                    </button>
                    {itemPopoverOpen && (
                      <div className="absolute bottom-10 left-0 z-30 w-[360px] rounded-[7px] border border-slate-200 bg-white p-3 shadow-xl dark:border-slate-700 dark:bg-slate-900">
                        <p className="text-xs font-semibold">
                          选择当前用户的商品
                        </p>
                        <div className="mt-2 flex gap-2">
                          <label
                            className="sr-only"
                            htmlFor="agent-debug-item-search"
                          >
                            按商品标题搜索
                          </label>
                          <input
                            id="agent-debug-item-search"
                            className={`${agentFieldClass} mt-0 py-2 text-xs`}
                            value={itemQuery}
                            placeholder="商品标题关键词"
                            onChange={(event) =>
                              setItemQuery(event.target.value)
                            }
                            onKeyDown={(event) => {
                              if (event.key === "Enter")
                                void searchLinkedItems();
                            }}
                          />
                          <button
                            type="button"
                            className={agentSecondaryButtonClass}
                            disabled={itemBusy}
                            onClick={() => void searchLinkedItems()}
                          >
                            {itemBusy ? (
                              <Loader2 className="animate-spin" size={14} />
                            ) : (
                              <Search size={14} />
                            )}
                            搜索
                          </button>
                        </div>
                        <div className="mt-2 max-h-64 space-y-1 overflow-y-auto">
                          <button
                            type="button"
                            className="w-full rounded-md px-2 py-2 text-left text-xs hover:bg-slate-100 dark:hover:bg-slate-800"
                            onClick={() => void chooseLinkedItem(null)}
                          >
                            解除商品关联
                          </button>
                          {itemOptions.map((item) => (
                            <button
                              type="button"
                              key={`${item.catalog_id}-${item.item_id}`}
                              className={`flex w-full items-center gap-2 rounded-md px-2 py-2 text-left text-xs hover:bg-slate-100 dark:hover:bg-slate-800 ${selectedLinkedItem?.item_id === item.item_id ? "bg-emerald-50 dark:bg-emerald-950/20" : ""}`}
                              onClick={() => void chooseLinkedItem(item)}
                            >
                              {item.image_url ? (
                                <img
                                  src={item.image_url}
                                  alt=""
                                  className="h-9 w-9 rounded object-cover"
                                />
                              ) : (
                                <PackageSearch
                                  size={22}
                                  className="text-slate-400"
                                />
                              )}
                              <span className="min-w-0">
                                <strong className="line-clamp-1">
                                  {item.title}
                                </strong>
                                <span className="mt-0.5 block truncate text-slate-500">
                                  {item.category ? `${item.category} · ` : ""}
                                  {item.status === "cataloged"
                                    ? "商品管理中"
                                    : item.status}
                                </span>
                              </span>
                            </button>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  <SectionHelp label="调试帮助">
                    测试用例只会填入输入框，不会自动提交。调试运行不会创建
                    Draft，也不会发送消息。
                  </SectionHelp>
                  <span
                    className={`text-[11px] tabular-nums ${input.length > 900 ? "text-amber-700 dark:text-amber-300" : "text-slate-400"}`}
                  >
                    {input.length}/1000
                  </span>
                </div>
              </div>
              {!activeCredential && (
                <div className="mb-2 flex items-center justify-between border-l-2 border-amber-500 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:bg-amber-950/20 dark:text-amber-100">
                  <span>当前用户没有已激活凭据，无法调用 DeepSeek。</span>
                  <button
                    type="button"
                    className="font-semibold underline"
                    onClick={() =>
                      navigate("/admin/agent/config?section=credentials")
                    }
                  >
                    前往配置
                  </button>
                </div>
              )}
              <div className="flex items-end gap-2">
                <label className="sr-only" htmlFor="agent-debug-composer">
                  输入调试问题
                </label>
                <textarea
                  ref={textareaRef}
                  id="agent-debug-composer"
                  name="agent-debug-composer"
                  className={`${agentFieldClass} mt-0 max-h-40 min-h-[46px] resize-none py-3`}
                  rows={1}
                  maxLength={1000}
                  value={input}
                  disabled={history?.archived}
                  placeholder={
                    history?.archived
                      ? "已归档 Session 为只读状态"
                      : selectedSession
                        ? "继续提问；Enter 发送，Shift+Enter 换行"
                        : "输入问题以创建新的 Session"
                  }
                  onCompositionStart={() => {
                    composingRef.current = true;
                  }}
                  onCompositionEnd={() => {
                    composingRef.current = false;
                  }}
                  onChange={(event) => {
                    setInput(event.target.value);
                    event.currentTarget.style.height = "auto";
                    event.currentTarget.style.height = `${Math.min(160, event.currentTarget.scrollHeight)}px`;
                  }}
                  onKeyDown={(event) => {
                    if (
                      shouldSubmitDebugComposer({
                        key: event.key,
                        shiftKey: event.shiftKey,
                        isComposing: event.nativeEvent.isComposing,
                        composingRef: composingRef.current,
                        running: running || submittingRef.current,
                        value: input,
                      })
                    ) {
                      event.preventDefault();
                      void send();
                    }
                  }}
                />
                <button
                  type="button"
                  className="inline-flex h-[46px] w-[46px] shrink-0 items-center justify-center rounded-[7px] bg-emerald-600 text-white hover:bg-emerald-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50"
                  disabled={
                    !input.trim() ||
                    running ||
                    history?.archived ||
                    !activeCredential
                  }
                  onClick={() => void send()}
                  aria-label="提交买家咨询"
                >
                  {running ? (
                    <Loader2 className="animate-spin" size={18} />
                  ) : (
                    <SendHorizontal size={18} />
                  )}
                </button>
              </div>
            </div>
          </main>

          {layout.rightCollapsed ? (
            <div />
          ) : (
            <PanelSeparator
              side="right"
              value={layout.rightWidth}
              onChange={(value) => updateLayout({ rightWidth: value })}
              onReset={() =>
                updateLayout({
                  rightWidth: DEFAULT_AGENT_DEBUG_LAYOUT.rightWidth,
                })
              }
            />
          )}

          <aside
            className={`agent-panel flex min-h-0 flex-col ${layout.rightCollapsed ? "invisible" : ""}`}
            aria-label="执行追踪"
          >
            <div className="agent-panel-header shrink-0 px-4 py-3">
              <div className="flex items-center justify-between">
                <h2 className="flex items-center gap-1.5 text-[15px] font-semibold">
                  <button
                    type="button"
                    className="rounded-md p-1 text-slate-500 hover:bg-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 dark:hover:bg-slate-800"
                    onClick={() => updateLayout({ rightCollapsed: true })}
                    aria-label="收起执行追踪"
                    aria-expanded={!layout.rightCollapsed}
                    title="收起执行追踪"
                  >
                    <PanelLeftClose size={16} />
                  </button>
                  执行追踪
                </h2>
                {traceState === "refreshing" && (
                  <span className="flex items-center gap-1 text-[11px] text-sky-600 dark:text-sky-300">
                    <Loader2 className="animate-spin" size={12} />
                    更新中
                  </span>
                )}
              </div>
            </div>
            {trace?.run && (
              <section
                className="shrink-0 border-b border-slate-200 px-4 py-3 dark:border-slate-800"
                aria-label="执行摘要"
              >
                <div className="flex items-center justify-between gap-3">
                  <h3 className="text-xs font-bold tracking-[.06em] text-slate-700 uppercase dark:text-slate-200">
                    执行摘要
                  </h3>
                  <button
                    type="button"
                    className="shrink-0 text-xs font-semibold text-emerald-700 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 dark:text-emerald-300"
                    aria-expanded={runSummaryOpen}
                    onClick={() => setRunSummaryOpen((value) => !value)}
                  >
                    {runSummaryOpen ? "收起" : "展开"}
                  </button>
                </div>
                {!runSummaryOpen && trace.run.failure_step ? (
                  <p className="mt-2 border-l-2 border-rose-500 pl-2 text-xs font-medium text-rose-700 dark:text-rose-300">
                    失败于 Step {trace.run.failure_step}：
                    {trace.run.failure_step_title}
                  </p>
                ) : null}
                {runSummaryOpen && (
                  <>
                    <dl className="mt-3 grid grid-cols-2 gap-2 text-xs 2xl:grid-cols-3">
                      {[
                        ["Run", `#${trace.run.id}`],
                        ["状态", statusLabel(trace.run.status)],
                        [
                          "总耗时",
                          duration(
                            trace.run.total_duration_ms ?? trace.run.elapsed_ms,
                          ),
                        ],
                        [
                          "客户端到服务端",
                          duration(trace.run.client_to_server_latency_ms),
                        ],
                        ["排队", duration(trace.run.queue_duration_ms)],
                        [
                          "实际处理",
                          duration(trace.run.processing_duration_ms),
                        ],
                        ["输入 Token", trace.run.prompt_tokens],
                        ["输出 Token", trace.run.completion_tokens],
                        ["缓存 Token", trace.run.cached_prompt_tokens || null],
                        ["总 Token", trace.run.total_tokens],
                        ["Provider 调用", trace.run.provider_call_count],
                        ["Tool 调用", trace.run.tool_call_count],
                        ["Retry", trace.run.retry_count],
                        ["Provider", trace.run.provider],
                        ["Model", trace.run.model],
                        ["Product Source", trace.run.product_source],
                        [
                          "Source Run",
                          trace.run.source_run_id
                            ? `#${trace.run.source_run_id}`
                            : null,
                        ],
                      ]
                        .filter(
                          ([, value]) =>
                            value !== null &&
                            value !== undefined &&
                            value !== "",
                        )
                        .map(([label, value]) => (
                          <div
                            key={String(label)}
                            className="min-w-0 border-l-2 border-slate-200 pl-2 dark:border-slate-700"
                          >
                            <dt className="text-[10px] text-slate-500 dark:text-slate-400">
                              {label}
                            </dt>
                            <dd className="mt-1 truncate font-semibold text-slate-900 dark:text-white">
                              {value}
                            </dd>
                          </div>
                        ))}
                    </dl>
                    <div className="mt-3 grid gap-2 text-xs">
                      <button
                        type="button"
                        className="flex items-center justify-between gap-2 rounded-md bg-slate-50 px-2 py-2 text-left dark:bg-slate-900"
                        onClick={() =>
                          void copyToClipboard(trace.run.correlation_id)
                        }
                      >
                        <span className="text-slate-500">Correlation ID</span>
                        <span className="truncate font-mono">
                          {trace.run.correlation_id}
                        </span>
                      </button>
                      <div className="grid grid-cols-2 gap-2 text-slate-500">
                        <span>
                          提交 · {date(trace.run.client_submitted_at)}
                        </span>
                        <span>接收 · {date(trace.run.server_received_at)}</span>
                        <span>
                          开始 ·{" "}
                          {date(
                            trace.run.processing_started_at ||
                              trace.run.started_at,
                          )}
                        </span>
                        <span>
                          完成 ·{" "}
                          {date(
                            trace.run.completed_at || trace.run.finished_at,
                          )}
                        </span>
                      </div>
                    </div>
                  </>
                )}
              </section>
            )}
            <div
              className="min-h-0 flex-1 overflow-y-auto"
              aria-label="执行 Timeline"
            >
              {traceState === "loading" && (
                <div className="space-y-2 p-4" aria-hidden="true">
                  {[1, 2, 3, 4].map((row) => (
                    <div
                      key={row}
                      className="h-14 animate-pulse rounded-[7px] bg-slate-100 dark:bg-slate-800"
                    />
                  ))}
                </div>
              )}
              <AgentExecutionStepTimeline
                steps={visibleTrace}
                onSelect={setSelectedStep}
              />
              {(trace?.trace.length || 0) > visibleTrace.length && (
                <button
                  type="button"
                  className="w-full border-t border-slate-200 p-3 text-xs font-semibold text-emerald-700 dark:border-slate-800 dark:text-emerald-300"
                  onClick={() => setTraceVisible((value) => value + 120)}
                >
                  继续显示{" "}
                  {Math.min(
                    120,
                    (trace?.trace.length || 0) - visibleTrace.length,
                  )}{" "}
                  个步骤
                </button>
              )}
              {!trace && traceState !== "loading" && (
                <div className="p-4">
                  <CompactEmpty
                    title="尚未选择 Run"
                    description="从中间对话轮次选择一次运行。"
                  />
                </div>
              )}
            </div>
          </aside>
        </div>
        <div className="sr-only" aria-live="polite">
          {running
            ? "调试运行进行中"
            : current?.status === "generated"
              ? "调试运行已完成"
              : currentError?.message || ""}
        </div>
        <AgentExecutionStepDrawer
          step={selectedStep}
          steps={trace?.trace || []}
          onSelectStep={setSelectedStep}
          onClose={() => setSelectedStep(null)}
        />
      </div>
    </AgentPageShell>
  );
}
