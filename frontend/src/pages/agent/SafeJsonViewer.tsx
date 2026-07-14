import { useMemo, useState } from "react";
import { Check, ChevronDown, ChevronRight, Copy } from "lucide-react";

const FORBIDDEN_KEYS = new Set([
  "authorization",
  "cookie",
  "api_key",
  "token",
  "secret",
  "reasoning_content",
  "raw_response",
  "raw_json",
  "cost_price",
]);
const PAGE_SIZE = 100;

type JsonPrimitive = string | number | boolean | null;
export type SafeJsonValue =
  JsonPrimitive | SafeJsonValue[] | { [key: string]: SafeJsonValue };

function sanitize(value: unknown, depth = 0): SafeJsonValue {
  if (depth > 12) return "[depth limit]";
  if (Array.isArray(value))
    return value.slice(0, 2000).map((item) => sanitize(item, depth + 1));
  if (value && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value as Record<string, unknown>)
        .filter(([key]) => !FORBIDDEN_KEYS.has(key.toLowerCase()))
        .map(([key, item]) => [key, sanitize(item, depth + 1)]),
    );
  }
  if (typeof value === "string") return value.slice(0, 8000);
  if (typeof value === "number" || typeof value === "boolean" || value === null)
    return value;
  return String(value ?? "");
}

const isBranch = (
  value: SafeJsonValue,
): value is SafeJsonValue[] | Record<string, SafeJsonValue> =>
  typeof value === "object" && value !== null;
const typeClass = (value: JsonPrimitive) =>
  value === null
    ? "text-slate-400"
    : typeof value === "string"
      ? "text-emerald-700 dark:text-emerald-300"
      : typeof value === "number"
        ? "text-blue-700 dark:text-blue-300"
        : "text-violet-700 dark:text-violet-300";
const primitiveText = (value: JsonPrimitive) =>
  value === null
    ? "null"
    : typeof value === "string"
      ? `"${value}"`
      : String(value);

function JsonNode({
  name,
  value,
  path,
  depth,
  expandSignal,
  collapseSignal,
}: {
  name: string;
  value: SafeJsonValue;
  path: string;
  depth: number;
  expandSignal: number;
  collapseSignal: number;
}) {
  const [manualOpen, setManualOpen] = useState(depth < 1);
  const [shown, setShown] = useState(PAGE_SIZE);
  const [copied, setCopied] = useState(false);
  const open =
    expandSignal > collapseSignal
      ? true
      : collapseSignal > expandSignal
        ? false
        : manualOpen;
  const entries = isBranch(value) ? Object.entries(value).slice(0, shown) : [];
  const copy = async () => {
    await navigator.clipboard.writeText(
      isBranch(value) ? JSON.stringify(value, null, 2) : String(value ?? ""),
    );
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1200);
  };
  if (!isBranch(value))
    return (
      <div
        className="group flex min-w-0 items-start py-0.5"
        role="treeitem"
        aria-level={depth + 1}
      >
        <span className="mr-1 w-4 shrink-0" aria-hidden="true" />
        <button
          type="button"
          className="break-all text-left text-sky-800 hover:underline dark:text-sky-300"
          onClick={() => void copy()}
          title={`复制 ${name} 的值`}
        >
          <span className="text-slate-700 dark:text-slate-200">{name}</span>
          <span className="text-slate-400">: </span>
          <span className={typeClass(value)}>{primitiveText(value)}</span>
        </button>
        <button
          type="button"
          className="ml-1 rounded p-0.5 text-slate-400 opacity-0 hover:bg-slate-200 group-hover:opacity-100 focus:opacity-100 dark:hover:bg-slate-700"
          aria-label={`复制 ${name} 的值`}
          title={`复制 ${name} 的值`}
          onClick={() => void copy()}
        >
          {copied ? <Check size={12} /> : <Copy size={12} />}
        </button>
      </div>
    );
  const empty = Object.keys(value).length === 0;
  return (
    <div role="treeitem" aria-expanded={open} aria-level={depth + 1}>
      <div className="group flex min-w-0 items-center py-0.5">
        <button
          type="button"
          className="flex min-w-0 items-center text-left focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/30"
          onClick={() => setManualOpen(!open)}
          aria-label={`${open ? "收起" : "展开"} ${name}`}
        >
          {open ? (
            <ChevronDown className="mr-1 shrink-0 text-slate-400" size={14} />
          ) : (
            <ChevronRight className="mr-1 shrink-0 text-slate-400" size={14} />
          )}
          <span className="break-all text-slate-800 dark:text-slate-100">
            {name}
          </span>
          <span className="ml-1 text-slate-400">
            {Array.isArray(value)
              ? `[${value.length}]`
              : `{${Object.keys(value).length}}`}
          </span>
        </button>
        <button
          type="button"
          className="ml-1 rounded p-0.5 text-slate-400 opacity-0 hover:bg-slate-200 group-hover:opacity-100 focus:opacity-100 dark:hover:bg-slate-700"
          aria-label={`复制 ${name}`}
          title={`复制 ${name}`}
          onClick={() => void copy()}
        >
          {copied ? <Check size={12} /> : <Copy size={12} />}
        </button>
      </div>
      {open && (
        <div
          className="ml-[7px] border-l border-slate-200 pl-3 dark:border-slate-700"
          role="group"
        >
          {empty ? (
            <div className="py-0.5 text-slate-400">
              {Array.isArray(value) ? "[]" : "{}"}
            </div>
          ) : (
            entries.map(([key, item]) => (
              <JsonNode
                key={`${path}.${key}`}
                name={key}
                value={item}
                path={`${path}.${key}`}
                depth={depth + 1}
                expandSignal={expandSignal}
                collapseSignal={collapseSignal}
              />
            ))
          )}
          {Object.keys(value).length > shown && (
            <button
              type="button"
              className="my-1 text-xs font-semibold text-emerald-700 hover:underline dark:text-emerald-300"
              onClick={() => setShown((current) => current + PAGE_SIZE)}
            >
              继续显示 {Math.min(PAGE_SIZE, Object.keys(value).length - shown)}{" "}
              项
            </button>
          )}
        </div>
      )}
    </div>
  );
}

export function SafeJsonViewer({
  value,
  label = "JSON 数据",
}: {
  value: unknown;
  label?: string;
}) {
  const safe = useMemo(() => sanitize(value), [value]);
  const [expandSignal, setExpandSignal] = useState(0);
  const [collapseSignal, setCollapseSignal] = useState(0);
  const [copied, setCopied] = useState(false);
  const copyAll = async () => {
    await navigator.clipboard.writeText(JSON.stringify(safe, null, 2));
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1200);
  };
  return (
    <section
      className="overflow-hidden rounded-lg border border-slate-200 bg-slate-50/70 dark:border-slate-700 dark:bg-slate-950/35"
      aria-label={label}
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-3 py-2 text-xs dark:border-slate-700">
        <span className="font-semibold text-slate-700 dark:text-slate-200">
          {label}
        </span>
        <div className="flex items-center gap-3">
          <button
            type="button"
            className="font-medium text-slate-600 hover:text-slate-950 dark:text-slate-300"
            onClick={() => setExpandSignal(Date.now())}
          >
            展开全部
          </button>
          <button
            type="button"
            className="font-medium text-slate-600 hover:text-slate-950 dark:text-slate-300"
            onClick={() => setCollapseSignal(Date.now())}
          >
            收起全部
          </button>
          <button
            type="button"
            className="inline-flex items-center gap-1 font-medium text-emerald-700 hover:text-emerald-900 dark:text-emerald-300"
            onClick={() => void copyAll()}
          >
            {copied ? <Check size={13} /> : <Copy size={13} />}复制
          </button>
        </div>
      </div>
      <div
        className="max-h-[520px] overflow-auto p-3 font-mono text-xs leading-5"
        role="tree"
        aria-label={label}
      >
        <JsonNode
          name="root"
          value={safe}
          path="root"
          depth={0}
          expandSignal={expandSignal}
          collapseSignal={collapseSignal}
        />
      </div>
    </section>
  );
}
