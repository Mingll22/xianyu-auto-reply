import type { ReactNode } from 'react'

export const agentCardClass = 'rounded-2xl border border-slate-200/90 bg-white p-5 shadow-sm shadow-slate-950/[0.025] dark:border-slate-700/90 dark:bg-slate-800/80 dark:shadow-black/10'
export const agentFieldClass = 'mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none transition focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/15 disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-500 dark:border-slate-600 dark:bg-slate-950/50 dark:text-slate-100 dark:disabled:bg-slate-800 dark:disabled:text-slate-400'
export const agentPrimaryButtonClass = 'inline-flex items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-semibold text-white shadow-sm shadow-emerald-950/15 transition hover:bg-emerald-700 focus:outline-none focus:ring-2 focus:ring-emerald-500/40 disabled:cursor-not-allowed disabled:opacity-60'
export const agentSecondaryButtonClass = 'inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 transition hover:border-slate-400 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-emerald-500/25 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200 dark:hover:border-slate-500 dark:hover:bg-slate-700'

export function AgentPageShell({ children }: { children: ReactNode }) {
  return <div className="mx-auto w-full max-w-[1600px] space-y-4">{children}</div>
}

export function AgentPageHeader({ title, description, eyebrow, actions }: { title: string; description: string; eyebrow?: string; actions?: ReactNode }) {
  return <header className="flex flex-wrap items-end justify-between gap-4 border-b border-slate-200/80 pb-4 dark:border-slate-700/80">
    <div className="max-w-3xl">
      {eyebrow && <p className="mb-1 text-xs font-semibold tracking-[0.16em] text-emerald-700 uppercase dark:text-emerald-300">{eyebrow}</p>}
      <h1 className="text-2xl font-semibold tracking-tight text-slate-950 dark:text-white">{title}</h1>
      <p className="mt-1.5 text-sm leading-6 text-slate-600 dark:text-slate-300">{description}</p>
    </div>
    {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
  </header>
}

export function AgentSectionCard({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <section className={`${agentCardClass} ${className}`}>{children}</section>
}

export function AgentNotice({ error }: { error: string | null }) {
  return error ? <p role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800 dark:border-rose-900/70 dark:bg-rose-950/30 dark:text-rose-200">加载失败：{error}</p> : null
}

export function AgentStatusTag({ value }: { value?: string | null }) {
  const normalized = value || 'unknown'
  const tone = normalized === 'healthy' || normalized === 'generated' || normalized === 'enabled'
    ? 'border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-900/70 dark:bg-emerald-950/40 dark:text-emerald-200'
    : normalized === 'disabled' || normalized === 'unconfigured' || normalized === 'unknown'
      ? 'border-slate-200 bg-slate-100 text-slate-700 dark:border-slate-600 dark:bg-slate-700/70 dark:text-slate-200'
      : 'border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-900/70 dark:bg-amber-950/35 dark:text-amber-200'
  return <span className={`inline-flex rounded-full border px-2 py-0.5 text-xs font-semibold ${tone}`}>{normalized}</span>
}
