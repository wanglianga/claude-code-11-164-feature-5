import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from 'react'
import { ApiError, ISSUE_LABEL, type Issue } from '../api'

// ------------------------------------------------------------ Toast
interface ToastItem { id: number; kind: 'info' | 'success' | 'error'; text: string }
const ToastCtx = createContext<(text: string, kind?: ToastItem['kind']) => void>(() => {})

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([])
  const push = useCallback((text: string, kind: ToastItem['kind'] = 'info') => {
    const id = Date.now() + Math.random()
    setItems((xs) => [...xs, { id, kind, text }])
    setTimeout(() => setItems((xs) => xs.filter((t) => t.id !== id)), 4200)
  }, [])
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toast-stack">
        {items.map((t) => (
          <div key={t.id} className={`toast ${t.kind}`}>{t.text}</div>
        ))}
      </div>
    </ToastCtx.Provider>
  )
}

export const useToast = () => useContext(ToastCtx)

// ------------------------------------------------------------ Modal
export function Modal({ title, onClose, children, footer, wide }: {
  title: string
  onClose: () => void
  children: ReactNode
  footer?: ReactNode
  wide?: boolean
}) {
  return (
    <div className="modal-mask" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose() }}>
      <div className={`modal ${wide ? 'wide' : ''}`} role="dialog">
        <div className="modal-head">
          <h3>{title}</h3>
          <button className="x-close" onClick={onClose} aria-label="关闭">✕</button>
        </div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-foot">{footer}</div>}
      </div>
    </div>
  )
}

// ------------------------------------------------------------ 状态徽章
const STATUS_STYLE: Record<string, string> = {
  consulting: 'badge-amber',
  approved: 'badge-green',
  rejected: 'badge-red',
  cancelled: 'badge-gray',
  pending: 'badge-gray',
  consented: 'badge-green',
  withdrawn: 'badge-red',
  stale: 'badge-amber',
  confirmed: 'badge-green',
  invalidated: 'badge-red',
  draft: 'badge-gray',
  published: 'badge-blue',
  awaiting: 'badge-amber',
  checked_in: 'badge-blue',
  completed: 'badge-green',
  // 候选征询（断言协议）
  accepted: 'badge-green',
  declined: 'badge-red',
  expired: 'badge-amber',
  superseded: 'badge-amber',
  closed: 'badge-gray',
}

export function StatusBadge({ status, label }: { status: string; label?: string }) {
  return <span className={`badge ${STATUS_STYLE[status] ?? 'badge-gray'}`}>{label ?? status}</span>
}

// ------------------------------------------------------------ 规则问题
export function IssueList({ issues, compact }: { issues: Issue[]; compact?: boolean }) {
  if (!issues.length) return <div className="alert alert-success mb-0">✅ 当前整周规则校验通过（重叠 / 10 小时休息 / 40 小时跨周工时 / 技能覆盖）。</div>
  return (
    <div>
      {issues.map((i, idx) => (
        <div className="issue-row" key={idx}>
          <span className="icode">[{ISSUE_LABEL[i.code] ?? i.code}]</span>
          <span>{i.message}{compact ? '' : ''}</span>
        </div>
      ))}
    </div>
  )
}

// ------------------------------------------------------------ 错误展示
export function ErrorBox({ error, onReload }: { error: unknown; onReload?: () => void }) {
  if (!error) return null
  const e = error instanceof ApiError ? error : new ApiError(0, { message: String(error) })
  const d = e.detail ?? {}
  return (
    <div className="alert alert-error">
      <div><b>操作未成功（{e.status || '网络'} · {e.code}）</b>：{e.message}</div>
      {Array.isArray(d.issues) && d.issues.length > 0 && (
        <ul>
          {d.issues.map((i: Issue, idx: number) => (
            <li key={idx}>[{ISSUE_LABEL[i.code] ?? i.code}] {i.message}</li>
          ))}
        </ul>
      )}
      {Array.isArray(d.consents) && d.consents.length > 0 && (
        <ul>
          {d.consents.map((c: any, idx: number) => (
            <li key={idx}>未就绪同意：{c.employee_id} 状态 {c.status}</li>
          ))}
        </ul>
      )}
      {d.current?.status && <div className="mt-8">服务器当前状态：<b>{d.current.status}</b>{onReload && <button className="btn btn-xs btn-ghost ml-12" onClick={onReload}>刷新最新状态</button>}</div>}
    </div>
  )
}

export function Loading({ text = '加载中…' }: { text?: string }) {
  return <div className="loading"><span className="spinner" />{text}</div>
}

export function Empty({ text }: { text: string }) {
  return <div className="empty">📭 {text}</div>
}

export function useAsync<T>(fn: () => Promise<T>, deps: any[]): {
  data: T | null
  loading: boolean
  error: unknown
  reload: () => void
} {
  const [data, setData] = useState<T | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [tick, setTick] = useState(0)
  const reload = useCallback(() => setTick((t) => t + 1), [])
  useEffect(() => {
    let alive = true
    setLoading(true)
    fn()
      .then((d) => { if (alive) { setData(d); setError(null) } })
      .catch((e) => { if (alive) setError(e) })
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick])
  return { data, loading, error, reload }
}
