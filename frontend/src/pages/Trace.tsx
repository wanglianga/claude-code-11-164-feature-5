import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api, type AuditEvent } from '../api'
import { ErrorBox, Loading, useAsync, useToast } from '../components/common'

const TYPE_BADGE: Record<string, string> = {
  'system.seed': 'badge-gray',
  'schedule.shift_created': 'badge-blue',
  'schedule.shift_updated': 'badge-blue',
  'schedule.shift_deleted': 'badge-gray',
  'schedule.published': 'badge-green',
  'commitment.confirmed': 'badge-green',
  'swap.created': 'badge-violet',
  'swap.consented': 'badge-green',
  'swap.withdrew': 'badge-red',
  'swap.consents_stale': 'badge-amber',
  'swap.approved': 'badge-green',
  'swap.rejected': 'badge-red',
  'swap.cancelled': 'badge-gray',
  'site.checkin': 'badge-blue',
  'site.handover_confirmed': 'badge-green',
  'catalog.skill_added': 'badge-teal',
  'catalog.skill_updated': 'badge-teal',
  'catalog.skill_deleted': 'badge-gray',
}

export default function TracePage() {
  const [params] = useSearchParams()
  const requestId = params.get('request') ?? ''
  const toast = useToast()
  const [shiftQuery, setShiftQuery] = useState('')
  const [shiftTrace, setShiftTrace] = useState<any | null>(null)
  const [shiftErr, setShiftErr] = useState('')

  const q = useAsync<{ events: AuditEvent[] }>(
    () => api('GET', `/audit?limit=300${requestId ? `&request_id=${requestId}` : ''}`),
    [requestId],
  )

  useEffect(() => {
    if (requestId) toast('已按申请过滤审计事件', 'info')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [requestId])

  async function lookupShift() {
    const code = shiftQuery.trim()
    if (!code) return
    setShiftErr(''); setShiftTrace(null)
    try {
      // 支持输入班次 id 或 code：先在周表中按 code 找 id
      let id = code
      if (!code.startsWith('sh-') && !code.startsWith('CUSTOM-')) {
        const w0 = await api<any>('GET', '/schedule/week?week=0')
        const w1 = await api<any>('GET', '/schedule/week?week=1')
        const all = [...(w0.shifts ?? []), ...(w1.shifts ?? [])]
        const hit = all.find((s: any) => s.code === code)
        if (!hit) throw new Error(`未找到班次编码 ${code}`)
        id = hit.id
      }
      setShiftTrace(await api('GET', `/schedule/shifts/${id}/trace`))
    } catch (e: any) {
      setShiftErr(e?.detail?.message ?? e.message ?? '查询失败')
    }
  }

  if (q.loading) return <Loading />
  if (q.error || !q.data) return <ErrorBox error={q.error} onReload={q.reload} />

  return (
    <div>
      <div className="page-head">
        <div>
          <h1>办理追溯</h1>
          <div className="sub">
            计划覆盖、员工同意、最终责任与实际值班都落到 append-only 审计事件与责任历史；
            一次有效办理（如换班批准）的责任变更、承诺与审计共享同一个 operation_id，可逐层追到单号与班次。
          </div>
        </div>
        <div className="actions">
          {requestId
            ? <Link className="btn btn-ghost" to="/trace">清除申请过滤</Link>
            : <Link className="btn btn-ghost" to="/swaps">查看换班单</Link>}
        </div>
      </div>

      <div className="card mb-16">
        <div className="card-title"><h2>按班次追溯全链路</h2><span className="hint">输入班次编码，如 W1-MON-A、W1-TUE-NIGHT-D、W1-EXPIRE-F</span></div>
        <div className="flex gap-8 wrap">
          <input className="input" style={{ maxWidth: 320 }} placeholder="班次 code 或 id" value={shiftQuery}
            onChange={(e) => setShiftQuery(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && lookupShift()} />
          <button className="btn btn-primary" onClick={lookupShift}>查询追溯链</button>
        </div>
        {shiftErr && <div className="alert alert-error mt-12">{shiftErr}</div>}
        {shiftTrace && (
          <div className="mt-16">
            <div className="kv mb-12">
              <dt>班次</dt><dd><b>{shiftTrace.shift.code}</b> · {shiftTrace.shift.range_text} · {shiftTrace.shift.post_name}</dd>
              <dt>当前承担</dt><dd>{shiftTrace.shift.assignee_name}（{shiftTrace.shift.status}）</dd>
              <dt>责任快照</dt><dd>{shiftTrace.shift.responsibility ? `${shiftTrace.shift.responsibility.assignee_name} · ${shiftTrace.shift.responsibility.source} · ${shiftTrace.shift.responsibility.published_text}` : '无'}</dd>
            </div>
            <h4 className="mb-8">责任变更历史</h4>
            {shiftTrace.history.length === 0 && <div className="empty">无</div>}
            {shiftTrace.history.map((h: any) => (
              <div className="chain-step" key={h.id}>
                <span className="badge badge-blue">{h.change_type}</span>
                <span>{h.old_employee_id ? `${h.old_employee_id} → ` : ''}<b>{h.employee_id}</b> · {h.note || ''} · op {h.operation_id}</span>
              </div>
            ))}
            <h4 className="mt-16 mb-8">承诺 / 交接</h4>
            {shiftTrace.commitments.map((c: any) => (
              <div className="chain-step" key={c.id}><span className={`badge ${c.status === 'confirmed' ? 'badge-green' : 'badge-red'}`}>{c.status}</span>
                <span>{c.employee_id} · {c.source}{c.ref_request_id ? ` · 申请 ${c.ref_request_id}` : ''} · {c.confirmed_clock_min} 坐标</span></div>
            ))}
            {shiftTrace.handover && (
              <div className="chain-step"><span className="badge badge-green">{shiftTrace.handover.status}</span>
                <span>接人 {shiftTrace.handover.incoming_employee_id} · 签到 {shiftTrace.handover.checked_in_clock_min} · 确认 {shiftTrace.handover.lead_confirmed_clock_min}</span></div>
            )}
          </div>
        )}
      </div>

      <div className="card">
        <div className="card-title">
          <h2>{requestId ? `申请 ${requestId} 的审计事件` : '全局审计事件流（最近 300 条）'}</h2>
          <span className="hint">时间为公司时钟坐标文本</span>
        </div>
        <div className="timeline">
          {q.data.events.map((e) => (
            <div key={e.id} className={`tl-item ${e.type === 'swap.approved' || e.type === 'site.handover_confirmed' || e.type === 'schedule.published' ? 'ok' : e.type === 'swap.rejected' || e.type === 'swap.withdrew' ? 'warn' : ''}`}>
              <div className="tl-time">{e.clock_text} · {e.actor_name}</div>
              <div className="tl-msg">
                <span className={`badge ${TYPE_BADGE[e.type] ?? 'badge-gray'}`} style={{ marginRight: 6 }}>{e.type}</span>
                {e.message}
                {e.request_id && <Link className="btn btn-xs btn-ghost" style={{ marginLeft: 8 }} to={`/swaps/${e.request_id}`}>申请详情</Link>}
                {e.shift_id && <span className="small muted" style={{ marginLeft: 8 }}>班次 {e.shift_id}</span>}
                <span className="small muted-3" style={{ display: 'block', marginTop: 2 }}>operation {e.operation_id}</span>
              </div>
            </div>
          ))}
        </div>
        {q.data.events.length === 0 && <div className="empty">暂无审计事件</div>}
      </div>
    </div>
  )
}
