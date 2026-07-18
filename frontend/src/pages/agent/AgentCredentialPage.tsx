import { useCallback, useEffect, useState } from "react";
import {
  KeyRound,
  Pencil,
  Plus,
  Power,
  Trash2,
  X,
} from "lucide-react";
import {
  activateAgentCredential,
  createAgentCredential,
  deleteAgentCredential,
  getAgentCredential,
  getAgentCredentials,
  testAgentCredential,
  updateAgentCredential,
  type AgentCredential,
} from "@/api/agent";
import { getApiErrorMessage } from "@/utils/apiError";
import {
  AgentPageHeader,
  AgentPageShell,
  AgentSectionCard,
  AgentStatusTag,
  CompactEmpty,
  SafeErrorPanel,
  agentFieldClass,
  agentPrimaryButtonClass,
  agentSecondaryButtonClass,
} from "./AgentPageLayout";

export function CredentialManager() {
  const [items, setItems] = useState<AgentCredential[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<{
    title: string;
    detail: string;
    code: string;
  } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [editing, setEditing] = useState<number | null>(null);
  const [form, setForm] = useState({ name: "", api_key: "", enabled: true });
  const presentError = (
    cause: unknown,
    operation:
      "create" | "read" | "test" | "activate" | "update" | "delete" | "list",
  ) => {
    const detail = getApiErrorMessage(cause, "凭据请求失败");
    if (detail.includes("凭据不存在"))
      return { title: "凭据不存在", detail, code: "credential_not_found" };
    if (detail.includes("无权限") || detail.includes("权限"))
      return { title: "无权限访问凭据", detail, code: "credential_forbidden" };
    const labels = {
      create: ["新增凭据失败", "credential_create_failed"],
      read: ["读取凭据失败", "credential_read_failed"],
      test: ["测试凭据失败", "credential_test_failed"],
      activate: ["激活凭据失败", "credential_activate_failed"],
      update: ["更新凭据失败", "credential_update_failed"],
      delete: ["删除凭据失败", "credential_delete_failed"],
      list: ["读取凭据列表失败", "credential_list_failed"],
    } as const;
    return { title: labels[operation][0], detail, code: labels[operation][1] };
  };
  const load = useCallback(async () => {
    try {
      setLoading(true);
      setItems(await getAgentCredentials());
      setError(null);
    } catch (cause) {
      setError(presentError(cause, "list"));
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => { const refresh = () => { if (!document.hidden) void load() }; window.addEventListener('focus', refresh); return () => window.removeEventListener('focus', refresh) }, [load]);
  const close = () => {
    setEditing(null);
    setForm({ name: "", api_key: "", enabled: true });
  };
  const openEdit = async (id: number) => {
    try {
      const item = await getAgentCredential(id);
      setEditing(id);
      setForm({ name: item.name, api_key: "", enabled: item.enabled });
      setError(null);
    } catch (cause) {
      setError(presentError(cause, "read"));
    }
  };
  const save = async () => {
    const isEditing = editing !== null && editing > 0;
    if (!form.name.trim() || (!isEditing && !form.api_key.trim())) {
      setError({
        title: "新增凭据失败",
        detail: "请填写凭据名称和 Key。",
        code: "credential_create_invalid",
      });
      return;
    }
    try {
      if (editing !== null && editing > 0)
        await updateAgentCredential(editing, {
          name: form.name.trim(),
          api_key: form.api_key || undefined,
          enabled: form.enabled,
        });
      else {
        const created = await createAgentCredential({
          ...form,
          name: form.name.trim(),
          api_key: form.api_key.trim(),
        });
        setItems((current) => [
          ...current.filter((item) => item.id !== created.id),
          created,
        ]);
      }
      close();
      setNotice("凭据已保存；请按需进行连接测试和激活。");
      await load();
    } catch (cause) {
      setError(presentError(cause, isEditing ? "update" : "create"));
    }
  };
  const action = async (
    kind: "activate" | "toggle" | "test" | "delete",
    item: AgentCredential,
  ) => {
    try {
      if (kind === "activate") await activateAgentCredential(item.id);
      if (kind === "toggle")
        await updateAgentCredential(item.id, { enabled: !item.enabled });
      if (kind === "test") {
        const result = await testAgentCredential(item.id);
        setNotice(
          result.success
            ? "连接测试成功。"
            : "连接测试未通过，请检查 Provider 地址与 Key。",
        );
      }
      if (kind === "delete") {
        if (!window.confirm(`删除凭据“${item.name}”？此操作不会影响历史 Run。`))
          return;
        await deleteAgentCredential(item.id);
      }
      await load();
    } catch (cause) {
      setError(
        presentError(
          cause,
          kind === "activate"
            ? "activate"
            : kind === "test"
              ? "test"
              : kind === "delete"
                ? "delete"
                : "update",
        ),
      );
    }
  };
  return (
    <AgentSectionCard className="p-0">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 p-5 dark:border-slate-700">
        <h2 className="font-semibold text-slate-950 dark:text-white">当前用户 Credential</h2>
        <div className="flex gap-2">
          <button
            type="button"
            className={agentPrimaryButtonClass}
            onClick={() => {
              close();
              setEditing(-1);
            }}
          >
            <Plus size={16} />
            添加凭据
          </button>
        </div>
      </div>
      {error && (
        <div className="p-5 pb-0">
          <SafeErrorPanel
            title={error.title}
            detail={error.detail}
            code={error.code}
          />
        </div>
      )}
      {notice && (
        <p className="mx-5 mt-4 rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-900 dark:bg-emerald-950/35 dark:text-emerald-100">
          {notice}
        </p>
      )}
      <div className="overflow-x-auto">
        {loading ? (
          <p className="p-6 text-sm text-slate-600 dark:text-slate-300">
            正在加载凭据…
          </p>
        ) : items.length === 0 ? (
          <div className="p-5">
            <CompactEmpty
              title="还没有可用凭据"
              description="添加当前平台用户的 Provider Key，随后测试并手动激活。"
              action={
                <button
                  type="button"
                  className={agentPrimaryButtonClass}
                  onClick={() => setEditing(-1)}
                >
                  <Plus size={16} />
                  添加凭据
                </button>
              }
            />
          </div>
        ) : (
          <table className="w-full min-w-[780px] text-sm">
            <thead className="bg-slate-50 text-left text-xs text-slate-500 dark:bg-slate-950/35 dark:text-slate-300">
              <tr>
                {[
                  "名称 / Key",
                  "状态",
                  "健康",
                  "最近测试",
                  "最近成功",
                  "操作",
                ].map((label) => (
                  <th className="px-5 py-3 font-semibold" key={label}>
                    {label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr
                  className="border-t border-slate-100 dark:border-slate-700/80"
                  key={item.id}
                >
                  <td className="px-5 py-4">
                    <p className="font-semibold text-slate-900 dark:text-white">
                      {item.name}
                      {item.active && (
                        <span className="ml-2 rounded-full bg-emerald-100 px-2 py-0.5 text-[11px] text-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-200">
                          当前生效
                        </span>
                      )}
                    </p>
                    <p className="mt-1 font-mono text-xs text-slate-500 dark:text-slate-400">
                      {item.masked_key}
                    </p>
                  </td>
                  <td className="px-5 py-4">
                    <AgentStatusTag
                      value={item.enabled ? "enabled" : "disabled"}
                    />
                  </td>
                  <td className="px-5 py-4">
                    <AgentStatusTag
                      value={item.last_test_status || "unknown"}
                    />
                  </td>
                  <td className="px-5 py-4 text-xs text-slate-600 dark:text-slate-300">
                    {item.last_test_at
                      ? new Date(item.last_test_at).toLocaleString()
                      : "未检测"}
                  </td>
                  <td className="px-5 py-4 text-xs text-slate-600 dark:text-slate-300">
                    {item.last_success_at
                      ? new Date(item.last_success_at).toLocaleString()
                      : "暂无"}
                  </td>
                  <td className="px-5 py-4">
                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        className="text-xs font-semibold text-emerald-700 hover:underline dark:text-emerald-300"
                        onClick={() => void action("activate", item)}
                      >
                        激活
                      </button>
                      <button
                        type="button"
                        className="text-xs font-semibold text-slate-700 hover:underline dark:text-slate-200"
                        onClick={() => void action("test", item)}
                      >
                        测试
                      </button>
                      <button
                        type="button"
                        className="text-xs font-semibold text-slate-700 hover:underline dark:text-slate-200"
                        onClick={() => void openEdit(item.id)}
                      >
                        <Pencil className="mr-1 inline" size={13} />
                        编辑
                      </button>
                      <button
                        type="button"
                        className="text-xs font-semibold text-slate-700 hover:underline dark:text-slate-200"
                        onClick={() => void action("toggle", item)}
                      >
                        <Power className="mr-1 inline" size={13} />
                        {item.enabled ? "停用" : "启用"}
                      </button>
                      <button
                        type="button"
                        className="text-xs font-semibold text-rose-700 hover:underline dark:text-rose-300"
                        onClick={() => void action("delete", item)}
                      >
                        <Trash2 className="mr-1 inline" size={13} />
                        删除
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      {editing !== null && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/45 p-4"
          role="dialog"
          aria-modal="true"
          aria-label={editing > 0 ? "编辑凭据" : "添加凭据"}
          onMouseDown={(event) => { if (event.target === event.currentTarget) setEditing(null); }}
        >
          <div className="w-full max-w-lg rounded-2xl bg-white shadow-2xl dark:bg-slate-900">
            <header className="flex items-center justify-between border-b border-slate-200 p-5 dark:border-slate-700">
              <div>
                <p className="text-xs font-semibold tracking-[.16em] text-emerald-700 uppercase dark:text-emerald-300">
                  当前平台用户
                </p>
                <h3 className="mt-1 font-semibold text-slate-950 dark:text-white">
                  {editing > 0 ? "编辑凭据" : "添加凭据"}
                </h3>
              </div>
              <button
                type="button"
                className="rounded-lg p-2 hover:bg-slate-100 dark:hover:bg-slate-800"
                onClick={close}
                aria-label="关闭"
              >
                <X size={18} />
              </button>
            </header>
            <div className="space-y-4 p-5">
              <label className="block text-sm font-medium">
                名称
                <input
                  className={agentFieldClass}
                  value={form.name}
                  onChange={(event) =>
                    setForm((current) => ({
                      ...current,
                      name: event.target.value,
                    }))
                  }
                  placeholder="例如：运营测试 Key"
                  autoFocus
                />
              </label>
              <label className="block text-sm font-medium">
                Provider Key
                <input
                  className={agentFieldClass}
                  type="password"
                  autoComplete="off"
                  value={form.api_key}
                  onChange={(event) =>
                    setForm((current) => ({
                      ...current,
                      api_key: event.target.value,
                    }))
                  }
                  placeholder={
                    editing > 0 ? "留空则保留原 Key" : "仅在本次保存时提交"
                  }
                />
                <span className="mt-1 block text-xs font-normal text-slate-500">
                  保存后只显示掩码，不会在运行记录中返回。
                </span>
              </label>
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={form.enabled}
                  onChange={(event) =>
                    setForm((current) => ({
                      ...current,
                      enabled: event.target.checked,
                    }))
                  }
                />
                保存后启用
              </label>
            </div>
            <footer className="flex justify-end gap-2 border-t border-slate-200 p-4 dark:border-slate-700">
              <button
                type="button"
                className={agentSecondaryButtonClass}
                onClick={close}
              >
                取消
              </button>
              <button
                type="button"
                className={agentPrimaryButtonClass}
                onClick={() => void save()}
              >
                <KeyRound size={16} />
                保存凭据
              </button>
            </footer>
          </div>
        </div>
      )}
    </AgentSectionCard>
  );
}

export function AgentCredentialPage() {
  return (
    <AgentPageShell>
      <AgentPageHeader
        eyebrow="Agent 管理"
        title="模型与凭据"
      />
      <CredentialManager />
    </AgentPageShell>
  );
}
