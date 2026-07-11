import { useEffect, useMemo, useState } from 'react'
import { FlaskConical, Moon, Sun } from 'lucide-react'
import { AgentDraftPanel } from './AgentDraftPanel'
import { DevFixtureDraftTransport, FIXTURE_CONVERSATIONS } from './devFixtureDraftTransport'

const ACTIVE_CONVERSATION_KEY = 'xianyu:agent-draft-fixture:active-conversation:v1'

export function FixtureChatNew() {
  const fixtureTransport = useMemo(() => new DevFixtureDraftTransport(), [])
  const [activeChatId, setActiveChatId] = useState(() => {
    const stored = window.sessionStorage.getItem(ACTIVE_CONVERSATION_KEY)
    return stored && FIXTURE_CONVERSATIONS.some((item) => item.chatId === stored) ? stored : FIXTURE_CONVERSATIONS[0].chatId
  })
  const [dark, setDark] = useState(false)
  const activeConversation = FIXTURE_CONVERSATIONS.find((item) => item.chatId === activeChatId) || FIXTURE_CONVERSATIONS[0]

  useEffect(() => { window.sessionStorage.setItem(ACTIVE_CONVERSATION_KEY, activeChatId) }, [activeChatId])

  return <main className={dark ? 'dark min-h-screen bg-slate-950' : 'min-h-screen bg-slate-100'}>
    <div className="min-h-screen p-5 text-slate-800 dark:text-slate-100">
      <header className="mx-auto mb-4 flex max-w-[1600px] items-center justify-between rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-950 shadow-sm dark:border-amber-700 dark:bg-amber-950/60 dark:text-amber-100">
        <span className="flex items-center gap-2 font-semibold"><FlaskConical className="h-4 w-4"/>开发 Fixture：仅本浏览器 sessionStorage，绝不连接真实会话、草稿或发送服务。</span>
        <button type="button" onClick={() => setDark((value) => !value)} className="rounded-md border border-amber-400/70 px-3 py-1.5 text-xs font-medium hover:bg-amber-100 dark:hover:bg-amber-900">{dark ? <Sun className="inline h-3.5 w-3.5"/> : <Moon className="inline h-3.5 w-3.5"/>} {dark ? '浅色' : '暗色'}</button>
      </header>
      <div className="mx-auto grid max-w-[1600px] min-h-[760px] grid-cols-[260px_minmax(0,1fr)_360px] overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <aside className="border-r border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-slate-900">
          <p className="px-2 pb-3 text-xs font-semibold uppercase tracking-[0.16em] text-slate-500">Fixture 会话</p>
          <div className="space-y-1">{FIXTURE_CONVERSATIONS.map((conversation) => <button type="button" key={conversation.chatId} onClick={() => setActiveChatId(conversation.chatId)} className={`w-full rounded-lg px-3 py-3 text-left text-sm transition ${activeChatId === conversation.chatId ? 'bg-emerald-100 font-semibold text-emerald-950 dark:bg-emerald-950/70 dark:text-emerald-100' : 'hover:bg-slate-100 dark:hover:bg-slate-800'}`}><span className="block">{conversation.title}</span><span className="mt-1 block text-xs font-normal text-slate-500 dark:text-slate-400">{conversation.buyer}</span></button>)}</div>
        </aside>
        <section className="flex min-w-0 flex-col bg-slate-50/50 dark:bg-slate-950/30">
          <div className="border-b border-slate-200 px-6 py-4 dark:border-slate-800"><p className="text-base font-semibold">{activeConversation.buyer}</p><p className="mt-1 text-xs text-slate-500">隔离演示会话 · 不含真实买家、商品或账号信息</p></div>
          <div className="min-h-0 flex-1 overflow-y-auto p-6"><div className="max-w-xl rounded-xl border border-slate-200 bg-white p-4 text-sm leading-6 shadow-sm dark:border-slate-800 dark:bg-slate-900">这是隔离的 Fixture 聊天正文。切换左侧会话可验证草稿状态和请求竞态保护。</div><div className="mt-5 max-w-xl rounded-xl bg-emerald-600 px-4 py-3 text-sm leading-6 text-white">客服工作台只会在人工确认后执行发送；本页面的确认操作是本地安全模拟。</div></div>
          <div className="border-t border-slate-200 p-4 dark:border-slate-800"><div className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-400 dark:border-slate-700 dark:bg-slate-900">Fixture 聊天输入框（只读演示）</div></div>
        </section>
        <aside className="min-w-0 overflow-y-auto border-l border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-slate-900"><AgentDraftPanel accountId="fixture-account" chatId={activeChatId} buyerId={activeConversation.buyer} transport={fixtureTransport} fixtureTransport={fixtureTransport}/></aside>
      </div>
    </div>
  </main>
}
