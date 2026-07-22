import { useEffect, useRef, useState } from "react";
import { Check, ChevronLeft, ChevronRight, Copy, ExternalLink, X } from "lucide-react";
import type {
  DebugLinkedItem,
  DebugPromptBlock,
  DebugStepDetail,
  DebugTraceMessage,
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
    <div className="flex flex-col gap-1 border-b border-slate-200/70 py-3 last:border-0 dark:border-slate-800">
      <dt className="text-xs font-medium text-slate-500 dark:text-slate-400">
        {label}
      </dt>
      <dd className="whitespace-pre-wrap break-words text-[15px] font-medium leading-6 text-slate-950 dark:text-slate-50">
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
  description,
  children,
}: {
  title: string;
  description?: string;
  children: React.ReactNode;
}) {
  return children ? (
    <section className="mt-8 first:mt-0">
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <h3 className="text-base font-semibold text-slate-950 dark:text-white">
          {title}
        </h3>
        {description ? (
          <p className="max-w-[72ch] text-xs leading-5 text-slate-500 dark:text-slate-400">
            {description}
          </p>
        ) : null}
      </div>
      <div className="mt-2">{children}</div>
    </section>
  ) : null;
}

function Disclosure({
  title,
  meta,
  description,
  children,
  defaultOpen = false,
}: {
  title: string;
  meta?: string;
  description?: string;
  children: React.ReactNode;
  defaultOpen?: boolean;
}) {
  return (
    <details open={defaultOpen || undefined} className="group border-y border-slate-200 dark:border-slate-800">
      <summary className="flex min-h-12 cursor-pointer list-none items-center justify-between gap-4 py-3 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-emerald-500 [&::-webkit-details-marker]:hidden">
        <span className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5">
          <span className="text-sm font-semibold text-slate-950 dark:text-white">{title}</span>
          {description ? <span className="min-w-0 text-xs leading-5 text-slate-500 dark:text-slate-400">{description}</span> : null}
        </span>
        <span className="shrink-0 text-xs font-medium text-slate-500 dark:text-slate-400">
          {meta || "查看详情"}
        </span>
      </summary>
      <div className="border-t border-slate-200 py-4 dark:border-slate-800">{children}</div>
    </details>
  );
}

type AssemblyTone = "base" | "custom" | "policy" | "sales" | "message" | "model" | "tool" | "check" | "final" | "neutral";
type AssemblyItem = {
  key: string;
  label: string;
  title: string;
  meta?: string;
  description?: string;
  tone?: AssemblyTone;
  body?: React.ReactNode;
};

const assemblyNodeTone: Record<AssemblyTone, string> = {
  base: "bg-cyan-100 text-cyan-800 ring-cyan-200 dark:bg-cyan-950 dark:text-cyan-200 dark:ring-cyan-800",
  custom: "bg-amber-100 text-amber-800 ring-amber-200 dark:bg-amber-950 dark:text-amber-200 dark:ring-amber-800",
  policy: "bg-violet-100 text-violet-800 ring-violet-200 dark:bg-violet-950 dark:text-violet-200 dark:ring-violet-800",
  sales: "bg-emerald-100 text-emerald-800 ring-emerald-200 dark:bg-emerald-950 dark:text-emerald-200 dark:ring-emerald-800",
  message: "bg-sky-100 text-sky-800 ring-sky-200 dark:bg-sky-950 dark:text-sky-200 dark:ring-sky-800",
  model: "bg-slate-900 text-white ring-slate-900 dark:bg-white dark:text-slate-950 dark:ring-white",
  tool: "bg-indigo-100 text-indigo-800 ring-indigo-200 dark:bg-indigo-950 dark:text-indigo-200 dark:ring-indigo-800",
  check: "bg-rose-100 text-rose-800 ring-rose-200 dark:bg-rose-950 dark:text-rose-200 dark:ring-rose-800",
  final: "bg-emerald-600 text-white ring-emerald-600 dark:bg-emerald-400 dark:text-emerald-950 dark:ring-emerald-400",
  neutral: "bg-slate-100 text-slate-700 ring-slate-200 dark:bg-slate-800 dark:text-slate-200 dark:ring-slate-700",
};

function AssemblyFlow({ items, label }: { items: AssemblyItem[]; label: string }) {
  if (!items.length) return null;
  return (
    <ol className="relative" aria-label={label}>
      {items.map((item, index) => (
        <li key={item.key} className="relative pb-7 pl-12 last:pb-0">
          {index < items.length - 1 ? (
            <span aria-hidden="true" className="absolute bottom-0 left-4 top-8 w-px bg-slate-300 dark:bg-slate-700" />
          ) : null}
          <span className={`absolute left-0 top-0 flex h-8 w-8 items-center justify-center rounded-full text-xs font-bold ring-1 ${assemblyNodeTone[item.tone || "neutral"]}`}>
            {index + 1}
          </span>
          <article className={`min-w-0 pb-6 ${index < items.length - 1 ? "border-b border-slate-200 dark:border-slate-800" : ""}`}>
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0">
                <p className="text-xs font-semibold text-slate-500 dark:text-slate-400">{item.label}</p>
                <h4 className="mt-1 text-[15px] font-semibold leading-6 text-slate-950 dark:text-white">{item.title}</h4>
              </div>
              {item.meta ? <p className="shrink-0 font-mono text-xs text-slate-500 dark:text-slate-400">{item.meta}</p> : null}
            </div>
            {item.description ? <p className="mt-2 max-w-[72ch] text-sm leading-6 text-slate-600 dark:text-slate-300">{item.description}</p> : null}
            {item.body ? <div className="mt-3">{item.body}</div> : null}
          </article>
        </li>
      ))}
    </ol>
  );
}

const promptTone: Record<DebugPromptBlock["key"], AssemblyTone> = {
  BASE: "base",
  CUSTOM: "custom",
  POLICY: "policy",
  SALES: "sales",
};

function promptAssemblyItems(blocks?: DebugPromptBlock[]): AssemblyItem[] {
  return (blocks || []).map((block) => ({
    key: `prompt-${block.key}`,
    label: block.key,
    title: block.title,
    meta: `v${block.version} · ${block.character_count} 字符${block.rule_count != null ? ` · ${block.rule_count} 条规则` : ""}`,
    description: block.summary,
    tone: promptTone[block.key],
    body: block.content ? (
      <Disclosure title="查看注入正文" meta={`${block.character_count} 字符`}>
        <pre className="whitespace-pre-wrap break-words bg-slate-50 px-4 py-3 font-sans text-sm leading-6 text-slate-800 dark:bg-slate-900 dark:text-slate-100">{block.content}</pre>
      </Disclosure>
    ) : (
      <p className="bg-slate-50 px-4 py-3 text-sm font-medium text-slate-700 dark:bg-slate-900 dark:text-slate-200">正文未持久化 · hash {block.content_hash?.slice(0, 16) || "—"}</p>
    ),
  }));
}

function normalizeTraceMessage(message: DebugTraceMessage): DebugTraceMessage {
  const content = String(message.content || "");
  if (!content.startsWith("{")) return message;
  try {
    const envelope = JSON.parse(content) as { role?: unknown; origin?: unknown; text?: unknown };
    if (typeof envelope.text !== "string") return message;
    return {
      ...message,
      role: typeof envelope.role === "string" ? envelope.role : message.role,
      origin: typeof envelope.origin === "string" ? envelope.origin : message.origin,
      content: envelope.text,
    };
  } catch {
    return message;
  }
}

const messageRoleLabel = (role: string) => role === "user"
  ? "买家消息"
  : role === "assistant"
    ? "客服消息"
    : role === "tool"
      ? "工具事实"
      : role === "system"
        ? "系统上下文"
        : role;

const messageSourceLabel = (source?: string | null, origin?: string | null) => {
  const labels: Record<string, string> = {
    debug_session: "调试会话",
    debug_simulation: "调试模拟",
    canonical: "已同步会话",
    human: "人工回复",
    agent_ai: "Agent 回复",
    agent_ai_edited: "人工修订回复",
    tool: "工具结果",
  };
  return [source, origin]
    .filter(Boolean)
    .map((value) => labels[String(value)] || String(value))
    .filter((value, index, values) => values.indexOf(value) === index)
    .join(" · ");
};

function formatTraceTime(value?: string | null) {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function parseSafeMessageJson(content?: string): Record<string, unknown> | null {
  if (!content?.trim().startsWith("{")) return null;
  try {
    const value = JSON.parse(content) as unknown;
    return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : null;
  } catch {
    return null;
  }
}

function toolMessageSummary(value: Record<string, unknown>) {
  const items = Array.isArray(value.items) ? value.items.filter((item) => item && typeof item === "object") as Array<Record<string, unknown>> : [];
  const item = value.item && typeof value.item === "object" && !Array.isArray(value.item) ? value.item as Record<string, unknown> : null;
  const products = item ? [item] : items;
  const titles = products.map((product) => String(product.title || product.display_name || product.product_id || "商品")).slice(0, 4);
  return {
    title: products.length ? `工具返回 ${products.length} 条商品事实` : "工具未返回匹配商品",
    titles,
  };
}

function truncatedToolMessageSummary(content?: string) {
  const trimmed = content?.trim() || "";
  if (!trimmed.startsWith("{") && !trimmed.startsWith("[")) return null;
  const titles: string[] = [];
  const pattern = /"(?:title|display_name)"\s*:\s*"((?:\\.|[^"\\])*)"/g;
  for (const match of trimmed.matchAll(pattern)) {
    try {
      const title = JSON.parse(`"${match[1]}"`) as unknown;
      if (typeof title === "string" && title && !titles.includes(title)) titles.push(title);
    } catch {
      // Ignore an incomplete final string; no raw fragment is rendered.
    }
    if (titles.length >= 3) break;
  }
  return {
    title: titles.length ? "旧版工具结果已安全摘要" : "旧版工具消息已按安全边界隐藏",
    titles,
  };
}

function TraceMessageContent({ message, emptyBodyText }: { message: DebugTraceMessage; emptyBodyText: string }) {
  const safeJson = message.role === "tool" ? parseSafeMessageJson(message.content) : null;
  if (safeJson) {
    const summary = toolMessageSummary(safeJson);
    return (
      <div>
        <p className="text-[15px] font-medium leading-6 text-slate-900 dark:text-slate-100">{summary.title}</p>
        {summary.titles.length ? (
          <ul className="mt-1 space-y-1 text-sm leading-5 text-slate-700 dark:text-slate-300">
            {summary.titles.map((title, index) => <li key={`${title}-${index}`}>· {title}</li>)}
          </ul>
        ) : null}
        <div className="mt-2">
          <Disclosure title="查看安全工具消息" meta="JSON">
            <SafeJsonViewer label="安全工具消息" value={safeJson} />
          </Disclosure>
        </div>
      </div>
    );
  }
  const truncatedSummary = message.role === "tool" ? truncatedToolMessageSummary(message.content) : null;
  if (truncatedSummary) {
    return (
      <div>
        <p className="text-[15px] font-medium leading-6 text-slate-900 dark:text-slate-100">{truncatedSummary.title}</p>
        {truncatedSummary.titles.length ? (
          <ul className="mt-1 space-y-1 text-sm leading-5 text-slate-700 dark:text-slate-300">
            {truncatedSummary.titles.map((title, index) => <li key={`${title}-${index}`}>· {title}</li>)}
          </ul>
        ) : null}
      </div>
    );
  }
  return (
    <p className="whitespace-pre-wrap break-words text-[15px] leading-6 text-slate-800 dark:text-slate-100">
      {message.content || emptyBodyText}
    </p>
  );
}

function ConversationTranscript({ messages }: { messages: DebugTraceMessage[] }) {
  if (!messages.length) return <p className="text-sm text-slate-600 dark:text-slate-300">没有可展示的消息。</p>;
  const normalized = messages.map(normalizeTraceMessage);
  let latestUserIndex = -1;
  normalized.forEach((message, index) => {
    if (message.role === "user") latestUserIndex = index;
  });
  const earlier = latestUserIndex > 0 ? normalized.slice(0, latestUserIndex) : [];
  const activeTurn = latestUserIndex >= 0 ? normalized.slice(latestUserIndex) : normalized;
  const renderMessages = (items: DebugTraceMessage[], keyPrefix: string) => (
    <ol className="divide-y divide-slate-200 dark:divide-slate-800">
      {items.map((message, index) => {
        const source = messageSourceLabel(message.source, message.origin);
        return (
          <li key={message.message_id || `${keyPrefix}-${message.role}-${index}`} className="py-3 first:pt-0 last:pb-0">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <p className="text-xs font-semibold text-slate-700 dark:text-slate-200">{messageRoleLabel(message.role)}</p>
              <p className="text-xs text-slate-500 dark:text-slate-400">{[source, formatTraceTime(message.created_at)].filter(Boolean).join(" · ")}</p>
            </div>
            <div className="mt-1.5"><TraceMessageContent message={message} emptyBodyText="该消息正文无法安全恢复。" /></div>
          </li>
        );
      })}
    </ol>
  );
  return (
    <div>
      {earlier.length ? (
        <Disclosure title={`更早的上下文消息 · ${earlier.length} 条`} meta="按需展开">
          {renderMessages(earlier, "earlier")}
        </Disclosure>
      ) : null}
      <div className={earlier.length ? "mt-4" : undefined}>
        <p className="mb-2 text-xs font-semibold text-slate-500 dark:text-slate-400">当前处理链 · {activeTurn.length} 条</p>
        {renderMessages(activeTurn, "active")}
      </div>
    </div>
  );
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
      <Section title="本轮咨询">
        <blockquote className="rounded-lg bg-slate-100 px-4 py-3 text-[15px] leading-6 text-slate-950 dark:bg-slate-900 dark:text-slate-50">
          {detail.user_message || "咨询正文不可恢复。"}
        </blockquote>
      </Section>
      {detail.linked_item ? (
        <Section title="咨询关联商品">
          <LinkedItemCard item={detail.linked_item} />
        </Section>
      ) : null}
      <Disclosure title="请求与接收信息" meta="追踪字段" description="用于定位请求来源，不参与回答内容。">
        <Rows
          values={[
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
          ]}
        />
      </Disclosure>
    </>
  );
}

function EnvironmentDetail({ detail }: { detail: DebugStepDetail }) {
  const replyPolicyItems: AssemblyItem[] = (detail.selected_reply_policies || []).map((policy) => ({
    key: `reply-policy-${policy.policy_id}-${policy.version}`,
    label: "REPLY POLICY",
    title: `已审核回复策略 #${policy.policy_id}`,
    meta: `v${policy.version}`,
    description: policy.safety_constraints.length
      ? `安全约束：${policy.safety_constraints.join(" · ")}`
      : undefined,
    tone: "policy",
    body: <Disclosure title="查看策略正文" meta="已审核"><p className="whitespace-pre-wrap break-words text-[15px] leading-6 text-slate-800 dark:text-slate-100">{policy.instructions}</p></Disclosure>,
  }));
  const injectionItems: AssemblyItem[] = [
    ...promptAssemblyItems(detail.prompt_composition),
    ...replyPolicyItems,
    {
      key: "context-entry",
      label: "NEXT",
      title: "进入消息上下文封装",
      description: "以上平台提示词、业务提示词、规则、销售策略和已审核回复策略按顺序注入后，再追加聊天消息。",
      tone: "neutral",
    },
  ];
  return (
    <>
      <Section title="本轮实际运行环境">
        <Rows
          values={[
            ["运行模式", detail.debug_mode ? "管理员手动调试" : null],
            ["Draft / 发送", detail.debug_mode ? "均禁止" : null],
            ["模型", [detail.provider, detail.model].filter(Boolean).join(" · ")],
            ["商品能力", `${detail.tool_names?.length || detail.allowed_tool_count || 0} 个授权工具`],
            ["安全策略", detail.safety_policy_version != null ? `v${detail.safety_policy_version}` : null],
            ["销售策略", detail.sales_policy_version != null ? `v${detail.sales_policy_version}` : null],
          ]}
        />
      </Section>
      <Disclosure title="运行边界、能力和版本" meta="完整配置" description="包含 owner scope、凭据健康、工具、数据源及策略版本。">
        <Rows
          values={[
            ["Owner scope", detail.owner_isolation],
            ["Credential", detail.credential_health],
            ["Timeout", detail.timeout_seconds != null ? `${detail.timeout_seconds}s` : null],
            ["最大工具轮次", detail.max_tool_rounds],
            ["Max tokens", detail.max_tokens],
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
            ["Safety Policy", detail.safety_policy_version != null ? `v${detail.safety_policy_version}` : null],
            ["Sales Policy", detail.sales_policy_version != null ? `v${detail.sales_policy_version}` : null],
          ]}
        />
      </Disclosure>
      {detail.prompt_composition?.length ? (
        <Section
          title="注入顺序"
          description="以下是进入模型前的真实线性顺序；正文默认收起，名称、版本和摘要保持可见。"
        >
          <AssemblyFlow items={injectionItems} label="运行上下文线性注入链" />
        </Section>
      ) : (
        <Section title="Prompt 安全投影（历史 Run）" description="旧 Run 缺少分块投影，只能展示仍在安全边界内的历史字段。">
          <Rows values={[["Platform Prompt", detail.system_prompt_hash ? `[正文隐藏] · ${detail.system_prompt_hash}` : null],["Business Prompt", detail.business_prompt],["公开销售策略", detail.sales_policy_public ? <SafeJsonViewer label="公开销售策略" value={detail.sales_policy_public} /> : null]]}/>
        </Section>
      )}
    </>
  );
}

function IdChips({ values }: { values?: string[] }) {
  if (!values?.length) return null;
  return (
    <ul className="flex flex-wrap gap-2" aria-label={`已验证商品，共 ${values.length} 个`}>
      {values.map((value) => (
        <li key={value} className="max-w-full break-all rounded-md bg-white px-2 py-1 font-mono text-xs text-slate-700 ring-1 ring-slate-200 dark:bg-slate-950 dark:text-slate-200 dark:ring-slate-700">
          {value}
        </li>
      ))}
    </ul>
  );
}

function ReplyPreview({
  label,
  content,
  emptyText,
}: {
  label: string;
  content?: string | null;
  emptyText?: string;
}) {
  if (content === PROTECTED_CANDIDATE_PLACEHOLDER) {
    return (
      <div className="rounded-xl border border-dashed border-amber-400 bg-amber-50 px-4 py-3 text-amber-950 dark:border-amber-800 dark:bg-amber-950/25 dark:text-amber-50">
        <p className="text-xs font-bold">{label} · 不可恢复</p>
        <p className="mt-2 text-sm leading-6">该候选命中了受保护内部内容，原始正文未持久化；这里只能确认候选曾生成，不能恢复其内容。</p>
      </div>
    );
  }
  if (!content) {
    return emptyText ? (
      <div className="rounded-xl border border-dashed border-rose-300 bg-rose-50 px-4 py-3 text-rose-950 dark:border-rose-900 dark:bg-rose-950/25 dark:text-rose-50">
        <p className="text-xs font-bold">{label}</p>
        <p className="mt-2 text-sm leading-6">{emptyText}</p>
      </div>
    ) : null;
  }
  return (
    <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-emerald-950 dark:border-emerald-900 dark:bg-emerald-950/25 dark:text-emerald-50">
      <p className="text-xs font-bold">{label}</p>
      <p className="mt-2 whitespace-pre-wrap break-words text-[15px] leading-6">{content}</p>
    </div>
  );
}

const PROTECTED_CANDIDATE_PLACEHOLDER = "[候选回复包含受保护内部内容，正文未保存]";

type ValidationCheck = NonNullable<DebugStepDetail["validation_checks"]>[number];

function FailedRuleLinks({ checks }: { checks: ValidationCheck[] }) {
  if (!checks.length) return null;
  return (
    <nav aria-label={`未通过规则，共 ${checks.length} 条`}>
      <div className="flex items-center justify-between gap-3">
        <p className="text-sm font-semibold text-rose-800 dark:text-rose-200">未通过规则</p>
        <span className="text-xs font-medium text-rose-700 dark:text-rose-300">{checks.length} 条</span>
      </div>
      <ol className="mt-2 divide-y divide-rose-200 border-y border-rose-200 dark:divide-rose-900 dark:border-rose-900">
        {checks.map((check, index) => (
          <li key={`${check.code || check.name}-${index}`}>
            {check.code ? (
              <a
                href={`/admin/agent/safety?rule=${encodeURIComponent(check.code)}`}
                target="_blank"
                rel="noreferrer"
                className="group flex min-h-11 items-center justify-between gap-3 py-2.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500"
                aria-label={`查看规则详情：${check.name}`}
              >
                <span className="min-w-0">
                  <span className="block text-sm font-semibold text-slate-950 group-hover:text-rose-800 dark:text-white dark:group-hover:text-rose-200">{check.name}</span>
                  <code className="mt-0.5 block truncate text-[11px] text-rose-700 dark:text-rose-300">{check.code}</code>
                </span>
                <span className="inline-flex shrink-0 items-center gap-1 text-xs font-semibold text-rose-700 dark:text-rose-300">
                  查看规则详情 <ExternalLink size={12} />
                </span>
              </a>
            ) : (
              <div className="flex min-h-11 items-center justify-between gap-3 py-2.5">
                <span className="text-sm font-semibold text-slate-950 dark:text-white">{check.name}</span>
                {check.error_code ? <code className="text-[11px] text-rose-700 dark:text-rose-300">{check.error_code}</code> : null}
              </div>
            )}
          </li>
        ))}
      </ol>
    </nav>
  );
}

function FailureOverview({
  step,
  detail,
  error,
}: {
  step: DebugTraceEvent;
  detail: DebugStepDetail;
  error: ReturnType<typeof presentAgentError>;
}) {
  const candidate = detail.candidate_answer || detail.corrected_candidate || detail.assistant_content;
  const candidateProtected = candidate === PROTECTED_CANDIDATE_PLACEHOLDER;
  const failedChecks = (detail.validation_checks || detail.validation_rules || []).filter((check) => check.status === "FAIL");
  const expectsCandidate = step.kind === "provider_call" || step.kind === "output_validation";
  const errorCode = detail.validation_code || error?.code || step.error_code;

  return (
    <section aria-labelledby="failure-overview-title">
      <div className="rounded-lg border border-rose-300 bg-rose-50 px-4 py-4 dark:border-rose-900 dark:bg-rose-950/25">
        <h3 id="failure-overview-title" className="text-lg font-semibold text-rose-950 dark:text-rose-50">
          {errorCode ? `失败 · ${errorCode}` : "本步骤执行失败"}
        </h3>
        <p className="mt-1 text-sm leading-6 text-rose-900/80 dark:text-rose-100/80">
          {detail.validation_reason || error?.safe_detail || step.summary || "服务端已记录失败终态，请查看下方安全证据。"}
        </p>
      </div>

      <div className="mt-4">
        {candidateProtected ? (
          <div className="rounded-xl border border-dashed border-amber-400 bg-amber-50 px-4 py-3 text-amber-950 dark:border-amber-800 dark:bg-amber-950/25 dark:text-amber-50">
            <p className="text-xs font-bold">候选输出不可恢复</p>
            <p className="mt-2 text-sm leading-6">
              该候选命中了受保护内部内容，Execution Event 只保存安全占位，原始正文未持久化，无法在调试页恢复。
            </p>
          </div>
        ) : candidate ? (
          <ReplyPreview label="失败时的候选输出（安全投影）" content={candidate} />
        ) : expectsCandidate ? (
          <ReplyPreview
            label="候选输出不可用"
            content={null}
            emptyText={detail.candidate_answer === ""
              ? "候选回复为空，校验器没有收到可展示给用户的正文。"
              : "本步骤的持久化 Execution Event 没有可恢复的候选正文；页面不会用 Prompt、日志或推测内容代替原始输出。"}
          />
        ) : null}
      </div>

      <div className="mt-4">
        <Rows values={[
          ["具体原因", detail.validation_reason],
          ["失败证据", detail.failure_evidence],
          ["失败片段", detail.failure_fragment],
          ["是否允许自动修正", yn(detail.allow_correction)],
          ["处置建议", error?.action || detail.action],
          ["历史终态补全", detail.terminal_inferred ? detail.terminal_evidence : null],
        ]} />
      </div>

      {failedChecks.length ? <div className="mt-4"><FailedRuleLinks checks={failedChecks} /></div> : null}
    </section>
  );
}

function ProductEvidenceList({ products }: { products?: DebugStepDetail["products"] }) {
  if (!products?.length) return null;
  return (
    <ol className="mt-3 divide-y divide-slate-200 border-y border-slate-200 dark:divide-slate-800 dark:border-slate-800">
      {products.map((item, index) => (
        <li key={item.product_id} className="py-3">
          <div className="flex items-start gap-3">
            <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-slate-900 text-xs font-bold text-white dark:bg-white dark:text-slate-950">{index + 1}</span>
            <div className="min-w-0">
              <p className="font-semibold text-slate-950 dark:text-white">{item.title}</p>
              <p className="mt-1 break-words text-xs leading-5 text-slate-600 dark:text-slate-300">
                {[item.product_id, item.brand, item.model_or_sku, item.sku, item.category_path, item.availability_state].filter(Boolean).join(" · ")}
              </p>
              {item.specification ? <p className="mt-2 text-sm leading-6 text-slate-800 dark:text-slate-100">{item.specification}</p> : null}
            </div>
          </div>
        </li>
      ))}
    </ol>
  );
}

function ContextDetail({ detail }: { detail: DebugStepDetail }) {
  const history = detail.history_messages || [];
  const recoveredCount = history.filter((message) => message.content_recovered).length;
  const packagedMessages: DebugTraceMessage[] = [
    ...history,
    ...(detail.user_message ? [{ role: "user", content: detail.user_message, source: "当前请求" }] : []),
  ];
  return (
    <>
      <Section
        title={`已封装消息 · ${packagedMessages.length} 条`}
        description="当前处理链直接展示；更早的对话按需展开，顺序与模型输入一致。"
      >
        {packagedMessages.length ? (
          <>
            {recoveredCount ? (
              <p className="mb-3 rounded-lg bg-slate-100 px-3 py-2 text-sm leading-6 text-slate-700 dark:bg-slate-900 dark:text-slate-200">
                其中 {recoveredCount} 条旧 Run 消息正文已通过同一会话的内容哈希精确恢复，原始 Execution Event 未被改写。
              </p>
            ) : null}
            <ConversationTranscript messages={packagedMessages} />
          </>
        ) : (
          <p className="rounded-lg bg-slate-50 px-4 py-3 text-sm text-slate-600 dark:bg-slate-900 dark:text-slate-300">本轮没有可展示的上下文消息。</p>
        )}
      </Section>
      {detail.linked_item ? (
        <Section title="关联商品快照" description="商品关联是本次 Run 的安全快照，不会改变上方消息的装配顺序。">
          <LinkedItemCard item={detail.linked_item} />
        </Section>
      ) : null}
      <Disclosure title="封装边界、意图和证据标识" meta="运行元数据" description="用于复核运行边界，不默认占用主阅读路径。">
        <Rows values={[
          ["纳入历史消息", detail.message_window_count],
          ["输入 Token 预算", detail.token_budget],
          ["商品意图", yn(detail.intent_details?.product_intent as boolean | undefined)],
          ["价格意图", yn(detail.price_intent)],
          ["计划动作", detail.intent_details?.requested_capability || detail.intent_details?.next_action],
          ["是否截断", yn(detail.truncated)],
          ["截断原因", detail.truncation_reason],
          ["Context hash", detail.context_hash],
        ]} />
        {detail.grounded_product_ids?.length ? (
          <div className="mt-3">
            <p className="mb-2 text-xs font-semibold text-slate-600 dark:text-slate-300">已带入的商品证据 ID</p>
            <IdChips values={detail.grounded_product_ids} />
          </div>
        ) : null}
      </Disclosure>
    </>
  );
}

function ProviderDetail({ detail, phase }: { detail: DebugStepDetail; phase?: string | null }) {
  const isCorrection = phase === "output_correction";
  const hasInput = Boolean(
    detail.provider || detail.model || detail.user_message || detail.linked_item ||
    detail.business_prompt || detail.system_prompt_hash || detail.tool_names?.length ||
    detail.tool_schema_summary || detail.tool_choice || detail.temperature != null ||
    detail.max_tokens != null || detail.timeout_seconds != null ||
    detail.safe_history?.length || detail.prompt_composition?.length
  );
  const hasCorrection = Boolean(detail.correction_reason || detail.correction_instruction || detail.previous_candidate || detail.corrected_candidate);
  const responseContent = detail.corrected_candidate || detail.assistant_content;
  const hasOutput = Boolean(detail.decision_type || responseContent || detail.tool_calls?.length || detail.finish_reason);
  const legacyPromptItems: AssemblyItem[] = [
    ...(detail.system_prompt_hash ? [{
      key: "legacy-platform-prompt",
      label: "BASE",
      title: "平台基础 Prompt",
      description: "历史 Run 只保留安全哈希，正文不可展示。",
      meta: detail.system_prompt_hash,
      tone: "base" as const,
    }] : []),
    ...(detail.business_prompt ? [{
      key: "legacy-business-prompt",
      label: "CUSTOM",
      title: "管理员业务提示词",
      tone: "custom" as const,
      body: <p className="whitespace-pre-wrap break-words text-[15px] leading-6 text-slate-800 dark:text-slate-100">{detail.business_prompt}</p>,
    }] : []),
  ];
  const safeHistory = detail.safe_history?.length
    ? detail.safe_history
    : detail.user_message
      ? [{ role: "user", content: detail.user_message, source: "当前请求" }]
      : [];
  const modelInputItems: AssemblyItem[] = [
    ...(detail.prompt_composition?.length ? promptAssemblyItems(detail.prompt_composition) : legacyPromptItems),
    {
      key: "model-call",
      label: "MODEL",
      title: [detail.provider, detail.model].filter(Boolean).join(" · ") || "模型调用",
      description: "上方 Prompt 与消息按显示顺序完成装配后，携带以下受控参数进入模型。",
      tone: "model",
      body: (
        <Rows values={[
          ["关联商品", detail.linked_item?.title],
          ["可用工具", detail.tool_names?.join("\n")],
          ["Tool schema", detail.tool_schema_summary],
          ["Tool choice", detail.tool_choice],
          ["Temperature", detail.temperature],
          ["Max tokens", detail.max_tokens],
          ["Timeout", detail.timeout_seconds != null ? `${detail.timeout_seconds}s` : null],
        ]} />
      ),
    },
  ];
  return (
    <>
      {hasOutput ? (
        <Section
          title={detail.decision_type === "CALL_TOOL" ? "本步决定：调用工具" : detail.decision_type === "CONTINUE" ? "本步决定：继续处理" : isCorrection ? "本步输出：修正候选" : "本步输出：候选回答"}
          description={detail.decision_type === "CALL_TOOL" ? "这是模型的中间决策，不会直接发送给买家。" : "这是本步骤保存的安全输出。"}
        >
          <div>
            {detail.tool_calls?.length ? (
              <ol className="divide-y divide-slate-200 border-y border-slate-200 dark:divide-slate-800 dark:border-slate-800" aria-label={`工具决策，共 ${detail.tool_calls.length} 项`}>
                {detail.tool_calls.map((call, index) => (
                  <li key={`${call.name}-${index}`} className="py-3">
                    <p className="font-semibold text-slate-950 dark:text-white">{index + 1}. {call.name}</p>
                    <div className="mt-2"><SafeJsonViewer label="批准参数" value={call.arguments} /></div>
                  </li>
                ))}
              </ol>
            ) : detail.decision_type === "ANSWER" || detail.decision_type === "CORRECT_ANSWER" || responseContent ? (
              <ReplyPreview label={isCorrection ? "修正后候选正文" : "候选回答正文"} content={responseContent} />
            ) : (
              <p className="mt-3 text-sm leading-6 text-slate-600 dark:text-slate-300">本次模型调用没有生成用户可见正文，运行时将继续进入下一阶段。</p>
            )}
            {detail.decision_type === "CALL_TOOL" && responseContent ? (
              <div className="mt-3 rounded-lg bg-slate-100 px-3 py-2 dark:bg-slate-900">
                <p className="text-xs font-semibold text-slate-600 dark:text-slate-300">模型附带说明 · 中间态，不发送</p>
                <p className="mt-1 text-sm leading-6 text-slate-800 dark:text-slate-100">{responseContent}</p>
              </div>
            ) : null}
          </div>
        </Section>
      ) : null}
      {isCorrection && hasCorrection ? (
        <Section title="修正来源" description="由上一版候选和服务端校验结果触发，不展示思维链。">
          <ReplyPreview label="修正前候选" content={detail.previous_candidate} />
          <div className="mt-3"><Rows values={[["修正原因", detail.correction_reason]]} /></div>
          {detail.correction_instruction ? (
            <div className="mt-3"><Disclosure title="查看完整修正指令" meta={`${detail.correction_instruction.length} 字符`}><p className="whitespace-pre-wrap break-words text-sm leading-6 text-slate-800 dark:text-slate-100">{detail.correction_instruction}</p></Disclosure></div>
          ) : null}
        </Section>
      ) : null}
      {safeHistory.length ? (
        <Disclosure title="本次调用的消息链" meta={`${safeHistory.length} 条 · 展开`}>
          <ConversationTranscript messages={safeHistory} />
        </Disclosure>
      ) : null}
      {hasInput ? (
        <Disclosure title="Prompt 注入和模型参数" meta={`${detail.prompt_composition?.length || legacyPromptItems.length} 层 Prompt`} description="消息链已在上方展示；这里保留 Prompt、工具 schema 和调用参数。">
          <AssemblyFlow items={modelInputItems} label="Prompt 与模型参数线性装配链" />
        </Disclosure>
      ) : null}
    </>
  );
}

function ToolDetail({ detail }: { detail: DebugStepDetail }) {
  const hasInput = Boolean(detail.arguments && Object.keys(detail.arguments).length);
  const childProducts = (detail.child_calls || []).flatMap((child) => {
    const products = child.output?.products;
    return Array.isArray(products) ? products.filter((product) => product && typeof product === "object") : [];
  }) as DebugStepDetail["products"];
  const displayedProducts = detail.products?.length ? detail.products : childProducts;
  const childResultCount = (detail.child_calls || []).reduce((total, child) => {
    const count = Number(child.output?.result_count);
    return total + (Number.isFinite(count) && count > 0 ? count : 0);
  }, 0);
  const displayedResultCount = detail.result_count ?? (detail.child_calls?.length ? childResultCount : undefined);
  const hasOutput = displayedResultCount != null || Boolean(
    detail.grounded_product_ids?.length || displayedProducts?.length ||
    detail.source_version != null || detail.latency_ms != null,
  );
  return (
    <>
      {hasOutput ? (
        <Section title={`工具结果${displayedResultCount != null ? ` · ${displayedResultCount} 条` : ""}`} description="这里只展示可供模型 grounding 的白名单事实，不展示原始上游响应。">
          <Rows values={[
            ["结果数", displayedResultCount],
            ["是否截断", yn(detail.truncated)],
          ]} />
          {displayedResultCount === 0 ? <p className="mt-3 rounded-lg bg-slate-100 px-3 py-2 text-sm text-slate-700 dark:bg-slate-900 dark:text-slate-200">本次调用没有找到匹配商品。</p> : null}
          <ProductEvidenceList products={displayedProducts} />
          {detail.grounded_product_ids?.length ? (
            <div className="mt-3"><Disclosure title="查看 grounding 商品 ID" meta={`${detail.grounded_product_ids.length} 个`}><IdChips values={detail.grounded_product_ids} /></Disclosure></div>
          ) : null}
        </Section>
      ) : null}
      {hasInput ? (
        <Section title="调用输入" description="服务端 Registry 批准后实际传给工具的参数。">
          <SafeJsonViewer label="批准参数" value={detail.arguments} />
        </Section>
      ) : null}
      {detail.child_calls?.length ? (
        <Section title={`并行子调用 · ${detail.child_calls.length}`}>
          <div className="space-y-2">
            {detail.child_calls.map((child) => {
              const products = Array.isArray(child.output?.products) ? child.output.products as Array<Record<string, unknown>> : [];
              const firstTitle = products[0]?.title ? String(products[0].title) : null;
              return (
                <Disclosure
                  key={child.tool_call_id}
                  title={[child.tool_name, firstTitle].filter(Boolean).join(" · ")}
                  meta={`${child.status === "success" ? "成功" : `失败 · ${child.error_code || "未知错误"}`} · ${child.latency_ms}ms`}
                >
                  <Rows values={[["Tool Call ID", child.tool_call_id], ["输入参数", <SafeJsonViewer key="input" label="输入参数" value={child.arguments} />], ["安全输出", <SafeJsonViewer key="output" label="安全输出" value={child.output} />]]} />
                </Disclosure>
              );
            })}
          </div>
        </Section>
      ) : null}
      <Disclosure title="工具执行信息" meta="来源与耗时">
        <Rows values={[
          ["稳定工具名", detail.tool_name],
          ["调用目的", detail.why],
          ["Attempt", detail.attempt],
          ["Timeout", detail.timeout_seconds != null ? `${detail.timeout_seconds}s` : null],
          ["Product Source", detail.source_id != null ? `#${detail.source_id} · v${detail.source_version}` : null],
          ["Source version", detail.source_version],
          ["Latency", detail.latency_ms != null ? `${detail.latency_ms}ms` : null],
        ]} />
      </Disclosure>
    </>
  );
}

function ValidationDetail({ detail, candidateAlreadyShown = false }: { detail: DebugStepDetail; candidateAlreadyShown?: boolean }) {
  const checks = detail.validation_checks || detail.validation_rules || [];
  const failedChecks = checks.filter((rule) => rule.status === "FAIL");
  const failedCount = failedChecks.length;
  const passedCount = checks.filter((rule) => rule.status === "PASS").length;
  const hasCandidate = Boolean(
    detail.candidate_answer ||
    detail.validation_code ||
    detail.failure_fragment ||
    detail.failure_evidence ||
    detail.allow_correction != null,
  );
  return (
    <>
      {hasCandidate && !candidateAlreadyShown ? (
        <Section title="被检查的候选回复">
          <ReplyPreview
            label="模型候选"
            content={detail.candidate_answer}
            emptyText="候选回复为空，校验器没有收到可展示给用户的正文。"
          />
          <div className="mt-3"><Rows values={[
            ["校验错误码", detail.validation_code],
            ["具体原因", detail.validation_reason],
            ["失败片段", detail.failure_fragment],
            ["检查对象", detail.failure_evidence],
            ["允许自动修正", yn(detail.allow_correction)],
          ]} /></div>
        </Section>
      ) : null}
      {checks.length ? (
        <Section title="校验规则结果">
          <p className={`rounded-lg px-3 py-2 text-sm font-medium ${failedCount ? "bg-rose-50 text-rose-900 dark:bg-rose-950/25 dark:text-rose-100" : "bg-emerald-50 text-emerald-900 dark:bg-emerald-950/25 dark:text-emerald-100"}`}>
            {failedCount ? `${failedCount} 条失败，${passedCount} 条通过` : `${passedCount} 条规则全部通过`}
          </p>
          {failedChecks.length && !candidateAlreadyShown ? <div className="mt-3"><FailedRuleLinks checks={failedChecks} /></div> : null}
          <div className="mt-3">
            <Disclosure title="全部校验规则" meta={`${checks.length} 条 · 展开`}>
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
            </Disclosure>
          </div>
        </Section>
      ) : null}
    </>
  );
}

function FinalDetail({ detail }: { detail: DebugStepDetail }) {
  return (
    <>
      <Section title="最终用户可见回答" description="这是本次 Run 唯一的 canonical assistant message；Debug 不创建 Draft，也不会发送。">
        <ReplyPreview label="Agent 最终回答" content={detail.assistant_content} />
        <div className="mt-3"><Rows values={[
          ["安全校验", detail.validation === "passed" ? "已通过服务端校验" : detail.validation],
          ["Draft / 发送", "不创建 / 不发送（Debug）"],
        ]} /></div>
      </Section>
      <Disclosure title="运行耗时分解" meta="时间线">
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
      </Disclosure>
    </>
  );
}

export function AgentExecutionStepDrawer({
  step,
  onClose,
  steps = [],
  onSelectStep,
}: {
  step: DebugTraceEvent | null;
  onClose: () => void;
  steps?: DebugTraceEvent[];
  onSelectStep?: (step: DebugTraceEvent) => void;
}) {
  const closeRef = useRef<HTMLButtonElement>(null);
  const drawerRef = useRef<HTMLElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!step) return;
    previousFocusRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
        return;
      }
      if (event.key !== "Tab" || !drawerRef.current) return;
      const focusable = Array.from(drawerRef.current.querySelectorAll<HTMLElement>(
        'button:not([disabled]), a[href], input:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      ));
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      previousFocusRef.current?.focus();
    };
  }, [onClose, step]);
  useEffect(() => {
    contentRef.current?.scrollTo({ top: 0 });
  }, [step]);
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
      <ValidationDetail detail={detail} candidateAlreadyShown={step.status === "failed"} />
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
  const currentIndex = steps.findIndex((candidate) =>
    candidate.step_id && step.step_id
      ? candidate.step_id === step.step_id
      : (candidate.display_order || candidate.sequence) === (step.display_order || step.sequence),
  );
  const previousStep = currentIndex > 0 ? steps[currentIndex - 1] : null;
  const nextStep = currentIndex >= 0 && currentIndex < steps.length - 1 ? steps[currentIndex + 1] : null;
  const technical = Object.fromEntries(Object.entries({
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
  }).filter(([, value]) => value !== null && value !== undefined && value !== ""));
  const hasTechnical = Object.keys(technical).length > 0;
  const hasMetrics = [detail.prompt_tokens, detail.completion_tokens, detail.cached_prompt_tokens, detail.total_tokens, detail.result_count, step.duration_ms].some((value) => value != null);
  return (
    <div
      className="agent-drawer-backdrop fixed inset-0 z-50 flex justify-end"
      role="dialog"
      aria-modal="true"
      aria-labelledby="agent-step-detail-title"
    >
      <button
        type="button"
        className="absolute inset-0 cursor-default bg-slate-950/35"
        onClick={onClose}
        aria-label="关闭步骤详情遮罩"
        tabIndex={-1}
      />
      <aside ref={drawerRef} className="agent-drawer-panel-right relative flex h-full w-full max-w-[1040px] flex-col bg-white shadow-2xl dark:bg-slate-950 sm:w-[min(94vw,1040px)]">
        <header className="flex items-start justify-between gap-4 border-b border-slate-200 px-5 py-4 dark:border-slate-800">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2 text-xs font-medium text-slate-500 dark:text-slate-400">
              <span>Step {step.display_order || step.sequence}{steps.length ? ` / ${steps.length}` : ""}</span>
              <span className={`rounded-full px-2 py-0.5 font-semibold ${step.status === "failed" ? "bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-200" : step.status === "running" ? "bg-sky-100 text-sky-800 dark:bg-sky-950 dark:text-sky-200" : "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200"}`}>{state}</span>
              {executionStepDuration(step) !== "—" ? <span>{executionStepDuration(step)}</span> : null}
              {Number(detail.attempt || 1) > 1 ? <span>Attempt {detail.attempt}</span> : null}
            </div>
            <div className="mt-2 flex flex-wrap items-baseline gap-x-2 gap-y-1">
              <h2 id="agent-step-detail-title" className="break-words text-xl font-semibold text-slate-950 dark:text-white">
                {executionStepTitle(step)}
              </h2>
              {step.summary && step.status !== "failed" ? (
                <p className="text-sm leading-5 text-slate-500 dark:text-slate-400">{step.summary}</p>
              ) : null}
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-1">
            {detail.correlation_id ? (
              <button type="button" className="inline-flex h-11 items-center gap-1 rounded-md px-2 text-xs font-semibold text-slate-600 hover:bg-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 dark:text-slate-300 dark:hover:bg-slate-800" onClick={() => void copy()} title="复制 Correlation ID">
                {copied ? <Check size={13} /> : <Copy size={13} />}
                <span className="hidden sm:inline">{copied ? "已复制" : "追踪 ID"}</span>
              </button>
            ) : null}
            <button ref={closeRef} type="button" className="flex h-11 w-11 items-center justify-center rounded-md text-slate-600 hover:bg-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 dark:text-slate-300 dark:hover:bg-slate-800" onClick={onClose} aria-label="关闭步骤详情" title="关闭步骤详情"><X size={20} /></button>
          </div>
        </header>
        {steps.length && onSelectStep ? (
          <nav className="flex items-center justify-between gap-3 border-b border-slate-200 bg-slate-50 px-4 py-2 dark:border-slate-800 dark:bg-slate-900" aria-label="步骤前后导航">
            <button type="button" disabled={!previousStep} onClick={() => previousStep && onSelectStep(previousStep)} className="inline-flex min-h-10 max-w-[45%] items-center gap-1 rounded-md px-2 text-left text-xs font-medium text-slate-700 hover:bg-white disabled:cursor-not-allowed disabled:opacity-35 dark:text-slate-200 dark:hover:bg-slate-800">
              <ChevronLeft size={15} /><span className="truncate">{previousStep ? `Step ${previousStep.display_order || previousStep.sequence} · ${executionStepTitle(previousStep)}` : "已经是第一步"}</span>
            </button>
            <button type="button" disabled={!nextStep} onClick={() => nextStep && onSelectStep(nextStep)} className="inline-flex min-h-10 max-w-[45%] items-center gap-1 rounded-md px-2 text-right text-xs font-medium text-slate-700 hover:bg-white disabled:cursor-not-allowed disabled:opacity-35 dark:text-slate-200 dark:hover:bg-slate-800">
              <span className="truncate">{nextStep ? `Step ${nextStep.display_order || nextStep.sequence} · ${executionStepTitle(nextStep)}` : "已经是最后一步"}</span><ChevronRight size={15} />
            </button>
          </nav>
        ) : null}
        <div ref={contentRef} className="min-h-0 flex-1 overflow-y-auto p-4 sm:p-5">
          {step.status === 'failed' ? <FailureOverview step={step} detail={detail} error={error} /> : null}
          <div className={step.status === 'failed' ? 'mt-7 border-t border-slate-200 pt-7 dark:border-slate-800' : undefined}>{detailView}</div>
          {hasMetrics ? (
            <div className="mt-7"><Disclosure title="运行指标" meta="耗时与 Token"><Rows values={[["耗时", executionStepDuration(step)], ["输入 tokens", detail.prompt_tokens], ["输出 tokens", detail.completion_tokens], ["缓存 tokens", detail.cached_prompt_tokens], ["总 tokens", detail.total_tokens], ["结果数", detail.result_count]]} /></Disclosure></div>
          ) : null}
          <div className="mt-7">
            <Disclosure title="追踪信息" meta={detail.correlation_id || "审计字段"}>
              <Rows values={[["输入", detail.data_flow?.input], ["处理", detail.data_flow?.process], ["输出", detail.data_flow?.output || step.summary], ["开始时间", step.started_at ? new Date(step.started_at).toLocaleString() : null], ["Correlation ID", detail.correlation_id]]} />
              {hasTechnical ? <div className="mt-4"><SafeJsonViewer label="安全技术投影" value={technical} /></div> : null}
            </Disclosure>
          </div>
        </div>
      </aside>
    </div>
  );
}
