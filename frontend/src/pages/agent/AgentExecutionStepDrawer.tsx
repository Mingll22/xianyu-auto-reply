import { useEffect, useRef, useState } from "react";
import { Check, Copy, ExternalLink, X } from "lucide-react";
import type {
  DebugLinkedItem,
  DebugStepDetail,
  DebugTraceEvent,
} from "@/api/agent";
import { copyToClipboard } from "@/utils/clipboard";
import { presentAgentError } from "./agentErrorPresentation";
import {
  executionStepDuration,
  executionStepTitle,
} from "./agentExecutionSteps";
import { SafeJsonViewer } from "./SafeJsonViewer";

function Field({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <div className="grid grid-cols-[minmax(120px,.34fr)_minmax(0,1fr)] items-baseline gap-4 border-b border-slate-200/70 py-3 last:border-0 dark:border-slate-800">
      <dt className="text-xs font-medium text-slate-500 dark:text-slate-400">
        {label}
      </dt>
      <dd className="whitespace-pre-wrap break-words text-[15px] font-semibold leading-6 text-slate-950 dark:text-slate-50">
        {children}
      </dd>
    </div>
  );
}

function Rows({
  values,
}: {
  values: Array<[string, React.ReactNode | null | undefined]>;
}) {
  const rows = values.filter(
    ([, value]) => value !== null && value !== undefined && value !== "",
  );
  return rows.length ? (
    <dl className="border-y border-slate-200/80 dark:border-slate-800">
      {rows.map(([label, value]) => (
        <Field key={label} label={label}>
          {value}
        </Field>
      ))}
    </dl>
  ) : null;
}

function Section({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return children ? (
    <section className="mt-5">
      <h3 className="text-sm font-semibold text-slate-950 dark:text-white">
        {title}
      </h3>
      <div className="mt-2">{children}</div>
    </section>
  ) : null;
}

const yn = (value: boolean | null | undefined) =>
  value == null ? null : value ? "是" : "否";
const ruleStatus = (value: string | undefined) =>
  value === "PASS" ? "PASS" : value === "FAIL" ? "FAIL" : "NOT_APPLICABLE";
const displayItemStatus = (value: string) =>
  value === "cataloged" ? "商品管理中（本地目录）" : value;

function LinkedItemCard({ item }: { item?: DebugLinkedItem | null }) {
  if (!item) return null;
  return (
    <div className="grid grid-cols-[56px_minmax(0,1fr)] gap-3 rounded-lg border border-emerald-200 bg-emerald-50/60 p-3 dark:border-emerald-900 dark:bg-emerald-950/20">
      {item.image_url ? (
        <img
          src={item.image_url}
          alt=""
          className="h-14 w-14 rounded-md object-cover"
        />
      ) : (
        <div className="flex h-14 w-14 items-center justify-center rounded-md bg-white text-[10px] font-bold text-slate-400 dark:bg-slate-900">
          ITEM
        </div>
      )}
      <div className="min-w-0">
        <p className="truncate text-sm font-semibold text-slate-950 dark:text-white">
          {item.title}
        </p>
        <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">
          Item ID · {item.item_id}
        </p>
        <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
          {[
            displayItemStatus(item.status),
            item.category,
            item.linked_product_id ? `Product ${item.linked_product_id}` : null,
          ]
            .filter(Boolean)
            .join(" · ")}
        </p>
        <a
          href={item.detail_path}
          className="mt-2 inline-flex items-center gap-1 text-xs font-semibold text-emerald-700 hover:underline dark:text-emerald-300"
        >
          商品管理详情
          <ExternalLink size={12} />
        </a>
      </div>
    </div>
  );
}

function RequestDetail({ detail }: { detail: DebugStepDetail }) {
  return (
    <>
      {detail.linked_item ? (
        <Section title="咨询商品">
          <LinkedItemCard item={detail.linked_item} />
        </Section>
      ) : null}
      <Section title="咨询内容">
        <Rows
          values={[
            ["用户问题", detail.user_message],
            ["字符数", detail.user_message?.length],
            [
              "接收时间",
              detail.received_at
                ? new Date(detail.received_at).toLocaleString()
                : null,
            ],
            ["Session", detail.session_id],
            ["Run", detail.run_id != null ? `#${detail.run_id}` : null],
            ["Request ID", detail.request_id],
            ["Correlation ID", detail.correlation_id],
          ]}
        />
      </Section>
    </>
  );
}

function EnvironmentDetail({ detail }: { detail: DebugStepDetail }) {
  return (
    <>
      <Section title="运行边界">
        <Rows
          values={[
            ["Owner scope", detail.owner_isolation],
            ["运行模式", detail.debug_mode ? "管理员手动调试" : null],
            ["Draft / 发送", detail.debug_mode ? "均禁止" : null],
          ]}
        />
      </Section>
      <Section title="模型与凭据">
        <Rows
          values={[
            ["Provider", detail.provider],
            ["Model", detail.model],
            ["Credential", detail.credential_health],
            [
              "Timeout",
              detail.timeout_seconds != null
                ? `${detail.timeout_seconds}s`
                : null,
            ],
            ["最大工具轮次", detail.max_tool_rounds],
            ["Max tokens", detail.max_tokens],
          ]}
        />
      </Section>
      <Section title="版本与能力">
        <Rows
          values={[
            ["Settings version", detail.settings_version],
            ["业务规则版本", detail.prompt_version],
            ["业务规则 hash", detail.system_prompt_hash],
            [
              "Product Source",
              detail.source_id != null
                ? `#${detail.source_id} · v${detail.source_version}`
                : null,
            ],
            ["工具组", detail.tool_names?.join("\n")],
            ["价格策略", detail.pricing_status],
          ]}
        />
      </Section>
      <Section title="实际注入的商品回复策略">
        <Rows
          values={[
            ["Business Prompt", detail.business_prompt],
            ["公开销售策略", detail.sales_policy_public ? <SafeJsonViewer label="公开销售策略" value={detail.sales_policy_public} /> : null],
            ["已审核策略数", detail.selected_reply_policies?.length],
          ]}
        />
        {detail.selected_reply_policies?.length ? (
          <div className="mt-3 divide-y divide-slate-200 border-y border-slate-200 dark:divide-slate-800 dark:border-slate-800">
            {detail.selected_reply_policies.map((policy) => (
              <div key={`${policy.policy_id}:${policy.version}`} className="grid grid-cols-[minmax(120px,.34fr)_minmax(0,1fr)] gap-4 py-3">
                <span className="text-xs font-medium text-slate-500">策略 #{policy.policy_id} · v{policy.version}</span>
                <div className="min-w-0"><p className="whitespace-pre-wrap text-[15px] font-semibold leading-6 text-slate-950 dark:text-slate-50">{policy.instructions}</p>{policy.safety_constraints.length ? <p className="mt-1 text-xs leading-5 text-slate-500">{policy.safety_constraints.join(" · ")}</p> : null}</div>
              </div>
            ))}
          </div>
        ) : null}
      </Section>
    </>
  );
}

function ContextDetail({ detail }: { detail: DebugStepDetail }) {
  const history = detail.history_messages || [];
  return (
    <>
      <Section title="本轮咨询">
        <Rows
          values={[
            ["当前问题", detail.user_message],
            ["关联库存 Product ID", detail.linked_item?.linked_product_id],
            ["纳入消息", detail.message_window_count],
            ["输入 Token 预算", detail.token_budget],
          ]}
        />
        <LinkedItemCard item={detail.linked_item} />
      </Section>
      {history.length ? (
        <Section title="会话窗口">
          <div className="space-y-2">
            {history.map((message, index) => (
              <div
                key={`${message.role}-${index}`}
                className="rounded-lg bg-slate-50 px-3 py-2 dark:bg-slate-900"
              >
                <p className="text-[10px] font-bold uppercase tracking-wider text-slate-500">
                  {message.role}
                  {message.created_at ? ` · ${message.created_at}` : ""}
                </p>
                <p className="mt-1 whitespace-pre-wrap text-sm leading-6">
                  {message.content}
                </p>
              </div>
            ))}
          </div>
        </Section>
      ) : null}
      <Section title="Grounding 与意图">
        <Rows
          values={[
            ["Grounded Product IDs", detail.grounded_product_ids?.join(", ")],
            [
              "商品意图",
              yn(detail.intent_details?.product_intent as boolean | undefined),
            ],
            ["价格意图", yn(detail.price_intent)],
            [
              "计划动作",
              detail.intent_details?.requested_capability ||
                detail.intent_details?.next_action,
            ],
            ["是否截断", yn(detail.truncated)],
            ["截断原因", detail.truncation_reason],
            ["Context hash", detail.context_hash],
          ]}
        />
      </Section>
    </>
  );
}

function ProviderDetail({
  detail,
  phase,
}: {
  detail: DebugStepDetail;
  phase?: string | null;
}) {
  const isCorrection = phase === "output_correction";
  const hasInput = Boolean(
    detail.provider ||
    detail.model ||
    detail.user_message ||
    detail.linked_item ||
    detail.business_prompt ||
    detail.system_prompt_hash ||
    detail.tool_names?.length ||
    detail.tool_schema_summary ||
    detail.tool_choice ||
    detail.temperature != null ||
    detail.max_tokens != null ||
    detail.timeout_seconds != null ||
    detail.safe_history?.length,
  );
  const hasOutput = Boolean(
    detail.decision_type ||
    detail.assistant_content ||
    detail.tool_calls?.length ||
    detail.finish_reason,
  );
  const hasCorrection = Boolean(
    detail.correction_reason ||
    detail.correction_instruction ||
    detail.previous_candidate ||
    detail.corrected_candidate,
  );
  return (
    <>
      {hasInput ? (
        <Section title="模型输入">
          <Rows
            values={[
              [
                "Provider / Model",
                [detail.provider, detail.model].filter(Boolean).join(" · "),
              ],
              ["用户问题", detail.user_message],
              ["关联商品", detail.linked_item?.title],
              ["Business Prompt", detail.business_prompt],
              [
                "Platform Prompt",
                detail.system_prompt_hash
                  ? `[平台安全规则已隐藏] · ${detail.system_prompt_hash}`
                  : null,
              ],
              ["工具", detail.tool_names?.join(", ")],
              ["Tool schema", detail.tool_schema_summary],
              ["Tool choice", detail.tool_choice],
              ["Temperature", detail.temperature],
              ["Max tokens", detail.max_tokens],
              [
                "Timeout",
                detail.timeout_seconds != null
                  ? `${detail.timeout_seconds}s`
                  : null,
              ],
            ]}
          />
          {detail.safe_history?.length ? (
            <div className="mt-2 space-y-2">
              {detail.safe_history.map((message, index) => (
                <div
                  key={`${message.role}-${index}`}
                  className="rounded-lg border border-slate-200 px-3 py-2 dark:border-slate-800"
                >
                  <span className="text-[10px] font-bold uppercase text-slate-500">
                    {message.role}
                  </span>
                  <p className="mt-1 whitespace-pre-wrap text-sm leading-6">
                    {message.content}
                  </p>
                </div>
              ))}
            </div>
          ) : null}
        </Section>
      ) : null}
      {isCorrection && hasCorrection ? (
        <Section title="修正依据">
          <Rows
            values={[
              ["上一次失败规则", detail.correction_reason],
              ["公开修正要求", detail.correction_instruction],
              ["修正前回答", detail.previous_candidate],
              ["修正后回答", detail.corrected_candidate],
            ]}
          />
        </Section>
      ) : null}
      {hasOutput ? (
        <Section title="模型输出">
          <Rows
            values={[
              ["Decision type", detail.decision_type],
              ["Assistant content", detail.assistant_content],
              ["Finish reason", detail.finish_reason],
            ]}
          />
          {detail.tool_calls?.length ? (
            <div className="mt-3">
              <SafeJsonViewer label="Tool calls" value={detail.tool_calls} />
            </div>
          ) : null}
          {!detail.assistant_content && detail.tool_calls?.length ? (
            <p className="mt-3 rounded-lg bg-slate-100 px-3 py-2 text-sm dark:bg-slate-900">
              模型未生成回复正文，决定调用{" "}
              {detail.tool_calls.length > 1
                ? `${detail.tool_calls.length} 个工具`
                : detail.tool_calls[0].name}
              。
            </p>
          ) : null}
        </Section>
      ) : null}
    </>
  );
}

function ToolDetail({ detail }: { detail: DebugStepDetail }) {
  const hasInput = Boolean(
    detail.arguments && Object.keys(detail.arguments).length,
  );
  const hasOutput =
    detail.result_count != null ||
    Boolean(
      detail.grounded_product_ids?.length ||
      detail.products?.length ||
      detail.source_version != null ||
      detail.latency_ms != null,
    );
  return (
    <>
      <Section title="工具操作">
        <Rows
          values={[
            ["稳定工具名", detail.tool_name],
            ["调用原因", detail.why],
            ["Attempt", detail.attempt],
            [
              "Timeout",
              detail.timeout_seconds != null
                ? `${detail.timeout_seconds}s`
                : null,
            ],
            [
              "Product Source",
              detail.source_id != null
                ? `#${detail.source_id} · v${detail.source_version}`
                : null,
            ],
          ]}
        />
      </Section>
      {hasInput ? (
        <Section title="输入">
          <SafeJsonViewer label="安全调用参数" value={detail.arguments} />
        </Section>
      ) : null}
      {detail.child_calls?.length ? (
        <Section title={`并行子调用 · ${detail.child_calls.length}`}>
          <div className="space-y-3">
            {detail.child_calls.map((child) => (
              <article
                key={child.tool_call_id}
                className="rounded-lg border border-slate-200 p-3 dark:border-slate-700"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="font-semibold text-slate-950 dark:text-white">
                      {child.tool_name}
                    </p>
                    <p className="mt-0.5 font-mono text-[11px] text-slate-500">
                      {child.tool_call_id}
                    </p>
                  </div>
                  <span
                    className={`text-xs font-semibold ${child.status === "success" ? "text-emerald-700" : "text-rose-700"}`}
                  >
                    {child.status === "success"
                      ? "成功"
                      : `失败 · ${child.error_code || ""}`}{" "}
                    · {child.latency_ms}ms
                  </span>
                </div>
                <div className="mt-3 grid gap-3 lg:grid-cols-2">
                  <SafeJsonViewer label="输入参数" value={child.arguments} />
                  <SafeJsonViewer label="安全输出" value={child.output} />
                </div>
              </article>
            ))}
          </div>
        </Section>
      ) : null}
      {hasOutput ? (
        <Section title="输出">
          <Rows
            values={[
              ["结果数", detail.result_count],
              ["Grounded Product IDs", detail.grounded_product_ids?.join(", ")],
              ["是否截断", yn(detail.truncated)],
              ["Source version", detail.source_version],
              [
                "Latency",
                detail.latency_ms != null ? `${detail.latency_ms}ms` : null,
              ],
            ]}
          />
          {detail.products?.length ? (
            <div className="mt-2 space-y-2">
              {detail.products.map((item) => (
                <div
                  key={item.product_id}
                  className="rounded-lg bg-slate-50 p-3 text-sm dark:bg-slate-900"
                >
                  <p className="font-semibold">{item.title}</p>
                  <p className="mt-1 text-xs leading-5 text-slate-600 dark:text-slate-300">
                    {[
                      item.product_id,
                      item.brand,
                      item.model_or_sku,
                      item.sku,
                      item.category_path,
                      item.availability_state,
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </p>
                  {item.specification ? (
                    <p className="mt-2 text-xs">{item.specification}</p>
                  ) : null}
                </div>
              ))}
            </div>
          ) : null}
        </Section>
      ) : null}
    </>
  );
}

function ValidationDetail({ detail }: { detail: DebugStepDetail }) {
  const checks = detail.validation_checks || detail.validation_rules || [];
  const hasCandidate = Boolean(
    detail.candidate_answer ||
    detail.validation_code ||
    detail.failure_fragment ||
    detail.failure_evidence ||
    detail.allow_correction != null,
  );
  return (
    <>
      {hasCandidate ? (
        <Section title="候选回复">
          <Rows
            values={[
              ["实际候选", detail.candidate_answer],
              ["校验错误码", detail.validation_code],
              ["失败证据", detail.failure_fragment],
              ["检查对象", detail.failure_evidence],
              ["允许修正", yn(detail.allow_correction)],
            ]}
          />
        </Section>
      ) : null}
      {checks.length ? (
        <Section title="逐条规则">
          <div className="space-y-2">
            {checks.map((rule, index) => (
              <div
                key={`${rule.name}-${index}`}
                className={`rounded-lg border p-3 text-sm ${rule.status === "FAIL" ? "border-rose-300 bg-rose-50 dark:border-rose-900 dark:bg-rose-950/25" : "border-slate-200 dark:border-slate-800"}`}
              >
                <div className="flex items-center justify-between gap-3">
                  <span className="font-semibold">{rule.name}</span>
                  <span
                    className={`text-[10px] font-bold ${rule.status === "FAIL" ? "text-rose-700 dark:text-rose-300" : "text-slate-500"}`}
                  >
                    {ruleStatus(rule.status)}
                  </span>
                </div>
                <Rows
                  values={[
                    [
                      "检查对象",
                      "check_object" in rule ? rule.check_object : null,
                    ],
                    [
                      "Grounded evidence",
                      "grounded_evidence" in rule
                        ? rule.grounded_evidence?.join(", ")
                        : null,
                    ],
                    [
                      "失败片段",
                      "failure_fragment" in rule ? rule.failure_fragment : null,
                    ],
                    ["错误码", rule.error_code],
                    [
                      "允许修正",
                      "allow_correction" in rule
                        ? yn(rule.allow_correction)
                        : null,
                    ],
                  ]}
                />
              </div>
            ))}
          </div>
        </Section>
      ) : null}
    </>
  );
}

function FinalDetail({ detail }: { detail: DebugStepDetail }) {
  return (
    <>
      <Section title="输出">
        <Rows
          values={[
            ["最终用户可见回答", detail.assistant_content],
            ["校验状态", detail.validation],
            ["进入 Draft", detail.debug_mode ? "否（Debug 模式）" : null],
          ]}
        />
      </Section>
      <Section title="耗时分解">
        <Rows
          values={[
            [
              "客户端提交",
              detail.client_submitted_at
                ? new Date(detail.client_submitted_at).toLocaleString()
                : null,
            ],
            [
              "服务端接收",
              detail.server_received_at
                ? new Date(detail.server_received_at).toLocaleString()
                : null,
            ],
            [
              "客户端到服务端",
              detail.client_to_server_latency_ms != null
                ? `${detail.client_to_server_latency_ms}ms`
                : null,
            ],
            [
              "排队等待",
              detail.queue_duration_ms != null
                ? `${detail.queue_duration_ms}ms`
                : null,
            ],
            [
              "实际处理",
              detail.processing_duration_ms != null
                ? `${detail.processing_duration_ms}ms`
                : null,
            ],
            [
              "总耗时",
              detail.total_duration_ms != null
                ? `${(detail.total_duration_ms / 1000).toFixed(1)}s`
                : null,
            ],
          ]}
        />
      </Section>
    </>
  );
}

export function AgentExecutionStepDrawer({
  step,
  onClose,
}: {
  step: DebugTraceEvent | null;
  onClose: () => void;
}) {
  const closeRef = useRef<HTMLButtonElement>(null);
  const [copied, setCopied] = useState(false);
  const [activeTab,setActiveTab]=useState<'flow'|'business'|'metrics'|'error'|'technical'>(()=>step?.status==='failed'&&step.kind!=='output_validation'?'error':'business');
  useEffect(() => {
    if (!step) return;
    closeRef.current?.focus(); setActiveTab(step.status==='failed'&&step.kind!=='output_validation'?'error':'business');
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose, step]);
  if (!step) return null;
  const detail = step.detail || {};
  const error = presentAgentError(step.error_code, detail.error || step.error);
  const eventType = detail.event_type;
  const copy = async () => {
    if (!detail.correlation_id) return;
    setCopied(await copyToClipboard(detail.correlation_id));
    window.setTimeout(() => setCopied(false), 1500);
  };
  const detailView =
    eventType === "request_received" ? (
      <RequestDetail detail={detail} />
    ) : eventType === "environment_loaded" ? (
      <EnvironmentDetail detail={detail} />
    ) : eventType === "context_packaged" ? (
      <ContextDetail detail={detail} />
    ) : step.kind === "provider_call" ? (
      <ProviderDetail detail={detail} phase={step.phase} />
    ) : step.kind === "tool_call" ? (
      <ToolDetail detail={detail} />
    ) : step.kind === "output_validation" ? (
      <ValidationDetail detail={detail} />
    ) : (
      <FinalDetail detail={detail} />
    );
  const state =
    step.status === "success"
      ? "成功"
      : step.status === "running"
        ? "运行中"
        : step.status === "partial"
          ? "部分成功"
          : "失败";
  const technical = {
    span_id: detail.span_id,
    parent_span_id: detail.parent_span_id,
    operation: detail.operation_kind,
    operation_index: detail.operation_index,
    event_sequence:
      detail.event_sequence_start != null
        ? `${detail.event_sequence_start}–${detail.event_sequence_end}`
        : undefined,
    event_type: eventType,
    prompt_or_config_hash: detail.system_prompt_hash,
  };
  return (
    <div
      className="fixed inset-0 z-50 flex justify-end"
      role="dialog"
      aria-modal="true"
      aria-label={`${executionStepTitle(step)}详情`}
    >
      <button
        type="button"
        className="absolute inset-0 cursor-default bg-slate-950/35"
        onClick={onClose}
        aria-label="关闭步骤详情遮罩"
      />
      <aside className="relative flex h-full w-full max-w-[760px] flex-col bg-white shadow-2xl dark:bg-slate-950 sm:w-[680px] xl:w-[740px]">
        <header className="flex items-start justify-between border-b border-slate-200 px-5 py-4 dark:border-slate-800">
          <div className="min-w-0">
            <p className="text-[11px] font-bold tracking-[.1em] text-slate-500 uppercase">
              Step {step.display_order || step.sequence}
            </p>
            <h2 className="mt-1 truncate text-xl font-semibold text-slate-950 dark:text-white">
              {executionStepTitle(step)}
            </h2>
            {detail.why && (
              <p className="mt-1 text-sm font-medium text-emerald-700 dark:text-emerald-300">
                {detail.why}
              </p>
            )}
            {step.summary && (
              <p className={`mt-1 text-sm ${detail.why ? 'text-slate-600 dark:text-slate-300' : 'font-medium text-emerald-700 dark:text-emerald-300'}`}>
                {step.summary}
              </p>
            )}
            <p className="mt-1.5 text-sm text-slate-700 dark:text-slate-200">
              {[
                state,
                step.started_at
                  ? new Date(step.started_at).toLocaleString()
                  : null,
                executionStepDuration(step),
                Number(detail.attempt || 1) > 1
                  ? `Attempt ${detail.attempt}`
                  : null,
              ]
                .filter(Boolean)
                .join(" · ")}
            </p>
            {detail.correlation_id ? (
              <button
                type="button"
                className="mt-2 inline-flex items-center gap-1 text-xs font-semibold text-emerald-700 dark:text-emerald-300"
                onClick={() => void copy()}
              >
                {copied ? <Check size={13} /> : <Copy size={13} />}
                {copied ? "已复制" : detail.correlation_id}
              </button>
            ) : null}
          </div>
          <button
            ref={closeRef}
            type="button"
            className="rounded-md p-2 text-slate-600 hover:bg-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 dark:text-slate-300 dark:hover:bg-slate-800"
            onClick={onClose}
            aria-label="关闭步骤详情"
            title="关闭步骤详情"
          >
            <X size={20} />
          </button>
        </header>
        <nav className="sticky top-0 z-10 flex gap-1 overflow-x-auto border-b border-slate-200 bg-white px-4 py-2 dark:border-slate-800 dark:bg-slate-950" aria-label="步骤详情标签">{([['flow','数据流'],['business','业务详情'],['metrics','指标'],...(error?[['error','错误与处置'] as const]:[]),['technical','技术信息']] as const).map(([key,label])=><button type="button" key={key} className={`whitespace-nowrap rounded-md px-3 py-2 text-sm font-semibold ${activeTab===key?'bg-slate-900 text-white':'text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800'}`} onClick={()=>setActiveTab(key)}>{label}</button>)}</nav>
        <div className="min-h-0 flex-1 overflow-y-auto p-5">
          {activeTab==='flow' && <Section title="数据流">
            <Rows
              values={[
                ["输入", detail.data_flow?.input],
                ["处理", detail.data_flow?.process],
                ["输出", detail.data_flow?.output || step.summary],
              ]}
            />
          </Section>}
          {activeTab==='business' && detailView}
          {activeTab==='metrics' && <Section title="指标">
            <Rows
              values={[
                ["耗时", executionStepDuration(step)],
                ["输入 tokens", detail.prompt_tokens],
                ["输出 tokens", detail.completion_tokens],
                ["缓存 tokens", detail.cached_prompt_tokens],
                ["总 tokens", detail.total_tokens],
                ["结果数", detail.result_count],
              ]}
            />
          </Section>}
          {activeTab==='error' && error ? (
            <Section title="错误与处置">
              <Rows
                values={[
                  ["错误码", detail.validation_code || error.code],
                  ["说明", error.safe_detail],
                  ["失败片段", detail.failure_fragment],
                  ["可修正", yn(detail.allow_correction)],
                  ["处置建议", error.action],
                ]}
              />
            </Section>
          ) : null}
          {activeTab==='technical' && <SafeJsonViewer label="安全技术投影" value={technical} />}
        </div>
      </aside>
    </div>
  );
}
