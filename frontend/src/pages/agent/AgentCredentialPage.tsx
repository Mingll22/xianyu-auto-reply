import { useEffect, useState } from 'react'
import { Eye, Plus, RefreshCw, Save, Trash2 } from 'lucide-react'
import { activateAgentCredential, createAgentCredential, deleteAgentCredential, getAgentCredential, getAgentCredentials, getAgentSettings, testAgentCredential, updateAgentCredential, updateAgentSettings, type AgentCredential, type AgentSettings } from '@/api/agent'
import { getApiErrorMessage } from '@/utils/apiError'
import { AgentPageHeader, AgentPageShell, AgentSectionCard, AgentStatusTag, agentFieldClass, agentPrimaryButtonClass, agentSecondaryButtonClass } from './AgentPageLayout'

export function AgentCredentialPage() {
  const [keys, setKeys] = useState<AgentCredential[]>([])
  const [settings, setSettings] = useState<AgentSettings | null>(null)
  const [notice, setNotice] = useState('')
  const [form, setForm] = useState({ name: '', api_key: '', enabled: true })
  const [editing, setEditing] = useState<number | null>(null)
  const load = async () => {
    try {
      const [list, config] = await Promise.all([getAgentCredentials(), getAgentSettings()])
      setKeys(list)
      setSettings(config)
    } catch (cause) { setNotice(getApiErrorMessage(cause, '加载失败')) }
  }
  useEffect(() => { void load() }, [])
  const submit = async () => {
    try {
      if (editing) await updateAgentCredential(editing, { name: form.name, api_key: form.api_key || undefined, enabled: form.enabled })
      else await createAgentCredential(form)
      setForm({ name: '', api_key: '', enabled: true })
      setEditing(null)
      setNotice('Key 已保存')
      await load()
    } catch (cause) { setNotice(getApiErrorMessage(cause, '保存失败')) }
  }
  const edit = async (id: number) => {
    try {
      const detail = await getAgentCredential(id)
      setEditing(id)
      setForm({ name: detail.name, api_key: '', enabled: detail.enabled })
      setNotice('已加载编辑信息；留空 Key 将保留原值')
    } catch (cause) { setNotice(getApiErrorMessage(cause, '无法读取 Key')) }
  }
  const op = async (actionName: 'activate' | 'test' | 'delete' | 'enable' | 'disable', id: number) => {
    try {
      if (actionName === 'activate') await activateAgentCredential(id)
      else if (actionName === 'test') { const result = await testAgentCredential(id); setNotice(result.message || '测试完成') }
      else if (actionName === 'delete') await deleteAgentCredential(id)
      else await updateAgentCredential(id, { enabled: actionName === 'enable' })
      await load()
    } catch (cause) { setNotice(getApiErrorMessage(cause, '操作失败')) }
  }
  const saveGlobal = async () => {
    if (!settings) return
    try {
      const result = await updateAgentSettings({ enabled: settings.enabled, base_url: settings.base_url, default_model: settings.default_model, thinking_enabled: settings.thinking_enabled, reasoning_effort: settings.reasoning_effort, request_timeout_seconds: settings.request_timeout_seconds })
      setSettings(result)
      setNotice('全局模型配置已保存')
    } catch (cause) { setNotice(getApiErrorMessage(cause, '保存失败')) }
  }
  return <AgentPageShell>
    <AgentPageHeader eyebrow="凭据与模型" title="AI Agent · Key 与模型" description="多 Key 管理；只有当前生效且启用的 Key 可被 Agent 使用。" actions={<button type="button" className={agentSecondaryButtonClass} onClick={() => void load()}><RefreshCw size={15}/>刷新</button>}/>
    {notice && <p role="status" className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200">{notice}</p>}
    <AgentSectionCard><div className="flex flex-wrap items-center justify-between gap-3"><div><h2 className="font-semibold text-slate-950 dark:text-white">Key 管理</h2><p className="mt-1 text-sm text-slate-600 dark:text-slate-300">新建、编辑和健康操作都保持显式人工确认。</p></div><button type="button" className={agentPrimaryButtonClass} onClick={() => { setEditing(null); setForm({ name: '', api_key: '', enabled: true }) }}><Plus size={16}/>新增 Key</button></div>
      <div className="mt-5 grid gap-4 md:grid-cols-3"><label className="text-sm font-medium text-slate-800 dark:text-slate-100" htmlFor="agent-credential-name">名称<input id="agent-credential-name" name="name" autoComplete="off" className={agentFieldClass} value={form.name} onChange={event => setForm({ ...form, name: event.target.value })}/></label><label className="text-sm font-medium text-slate-800 dark:text-slate-100" htmlFor="agent-credential-key">{editing ? '新 Key（留空保留原值）' : 'DeepSeek Key'}<input id="agent-credential-key" name="api_key" autoComplete="new-password" className={agentFieldClass} type="password" value={form.api_key} onChange={event => setForm({ ...form, api_key: event.target.value })}/></label><div className="flex items-end gap-3"><label className="flex items-center gap-2 pb-2 text-sm font-medium text-slate-800 dark:text-slate-100" htmlFor="agent-credential-enabled"><input id="agent-credential-enabled" name="enabled" type="checkbox" checked={form.enabled} onChange={event => setForm({ ...form, enabled: event.target.checked })}/>启用</label><button type="button" className={agentPrimaryButtonClass} onClick={() => void submit()}>{editing ? '保存编辑' : '创建'}</button></div></div>
      <div className="mt-6 overflow-x-auto"><table className="min-w-full text-sm"><thead><tr className="border-b border-slate-200 text-left text-xs text-slate-600 dark:border-slate-700 dark:text-slate-300">{['名称', 'Key 掩码', '启用', '健康状态', '最近测试', '版本', '当前生效', '操作'].map(label => <th key={label} className="whitespace-nowrap p-3">{label}</th>)}</tr></thead><tbody>{keys.map(key => <tr key={key.id} className="border-b border-slate-200 dark:border-slate-700"><td className="p-3 font-medium">{key.name}</td><td className="p-3 font-mono text-xs">{key.masked_key}</td><td className="p-3"><AgentStatusTag value={key.enabled ? 'enabled' : 'disabled'}/></td><td className="p-3"><AgentStatusTag value={key.last_test_status || 'unconfigured'}/></td><td className="p-3 text-xs text-slate-600 dark:text-slate-300">{key.last_test_at || '-'}</td><td className="p-3">v{key.credential_version}</td><td className="p-3">{key.active ? <AgentStatusTag value="healthy"/> : '-'}</td><td className="whitespace-nowrap p-3"><div className="flex flex-wrap gap-2"><button type="button" className="text-xs font-semibold text-slate-700 hover:underline dark:text-slate-200" onClick={() => void edit(key.id)} aria-label={`编辑 ${key.name}`}><Eye size={15}/></button><button type="button" className="text-xs font-semibold text-slate-700 hover:underline dark:text-slate-200" onClick={() => void op('test', key.id)}>测试</button>{!key.active && <button type="button" className="text-xs font-semibold text-emerald-700 hover:underline dark:text-emerald-300" onClick={() => void op('activate', key.id)}>设为生效</button>}<button type="button" className="text-xs font-semibold text-slate-700 hover:underline dark:text-slate-200" onClick={() => void op(key.enabled ? 'disable' : 'enable', key.id)}>{key.enabled ? '停用' : '启用'}</button>{!key.active && <button type="button" className="text-xs font-semibold text-rose-700 hover:underline dark:text-rose-300" onClick={() => void op('delete', key.id)} aria-label={`删除 ${key.name}`}><Trash2 size={15}/></button>}</div></td></tr>)}</tbody></table></div>
      {keys.length === 0 && <p className="py-8 text-center text-sm text-slate-600 dark:text-slate-300">暂无 Key 记录</p>}
    </AgentSectionCard>
    {settings && <AgentSectionCard><h2 className="font-semibold text-slate-950 dark:text-white">全局模型配置</h2><p className="mt-1 text-sm text-slate-600 dark:text-slate-300">保存前不会变更 Agent 状态或模型配置。</p><div className="mt-4 grid gap-4 md:grid-cols-3"><label className="flex items-center gap-2 self-end text-sm font-medium text-slate-800 dark:text-slate-100" htmlFor="agent-global-enabled"><input id="agent-global-enabled" name="enabled" type="checkbox" checked={settings.enabled} onChange={event => setSettings({ ...settings, enabled: event.target.checked })}/>Agent 总开关</label><label className="text-sm font-medium text-slate-800 dark:text-slate-100" htmlFor="agent-global-base-url">Base URL<input id="agent-global-base-url" name="base_url" autoComplete="url" className={agentFieldClass} value={settings.base_url} onChange={event => setSettings({ ...settings, base_url: event.target.value })}/></label><label className="text-sm font-medium text-slate-800 dark:text-slate-100" htmlFor="agent-global-model">默认模型<input id="agent-global-model" name="default_model" autoComplete="off" className={agentFieldClass} value={settings.default_model} onChange={event => setSettings({ ...settings, default_model: event.target.value })}/></label></div><button type="button" className={`${agentPrimaryButtonClass} mt-4`} onClick={() => void saveGlobal()}><Save size={15}/>保存配置</button></AgentSectionCard>}
  </AgentPageShell>
}
