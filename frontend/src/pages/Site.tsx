import { useState } from 'react'
import { api, type Board, type BoardEntry } from '../api'
import { useAuth } from '../auth'
import { ErrorBox, Loading, StatusBadge, useAsync, useToast } from '../components/common'
import { fmtDuration, fmtHM } from '../format'

export default function SitePage() {
  const { employee } = useAuth()
  const toast = useToast()
  const [day, setDay] = useState<number | null>(null)
  const q = useAsync<Board>(() => api('GET', `/site/board${day === null ? '' : `?day=${day}`}`), [day])
  const dutyQ = useAsync<{ on_duty: BoardEntry[] }>(() => api('GET', '/site/on-duty'), [])
  const [busyId, setBusyId] = useState('')

  const isLead = employee?.role === 'lead' || employee?.role === 'supervisor'
  const meId = employee?.id ?? ''

  async function checkin(e: BoardEntry) {
    setBusyId(e.id)
    try {
      const b = await api<Board>('POST', '/site/checkin', { shift_id: e.id })
      setDay(b.day_index)
      toast(`已记录 ${e.code} 接班签到${e.late_minutes ? `（迟到 ${e.late_minutes} 分钟）` : '（准时）'}，待负责人确认`, 'success')
      q.reload(); dutyQ.reload()
    } catch (err: any) {
      toast(err?.detail?.message ?? err.message ?? '签到失败', 'error')
    } finally {
      setBusyId('')
    }
  }

  async function confirm(e: BoardEntry) {
    setBusyId(e.id)
    try {
      const b = await api<Board>('POST', '/site/confirm', { shift_id: e.id })
      setDay(b.day_index)
      toast(`已确认 ${e.code} 实际交接完成，${e.actual_employee?.name ?? e.expected.assignee_name} 成为在岗人`, 'success')
      q.reload(); dutyQ.reload()
    } catch (err: any) {
      toast(err?.detail?.message ?? err.message ?? '确认失败', 'error')
    } finally {
      setBusyId('')
    }
  }

  if (q.loading) return <Loading />
  if (q.error || !q.data) return <ErrorBox error={q.error} onReload={q.reload} />
  const board = q.data

  return (
    <div>
      <div className="page-head">
        <div>
          <h1>现场接班</h1>
          <div className="sub">
            现场签到与发布计划分开：计划只显示<b>预计接人</b>；接班员工签到 + 现场负责人确认实际交接后，
            现场责任才变为在岗人。主管批准换班 ≠ 人在现场；迟到未交接时现场列始终是「待接」。
          </div>
        </div>
        <div className="actions">
          <button className="btn btn-ghost btn-sm" onClick={() => setDay(Math.max(0, board.day_index - 1))}>← 前一天</button>
          <span className="badge badge-blue" style={{ fontSize: 13, padding: '6px 14px' }}>{board.day_text}（第 {board.day_index} 天）</span>
          <button className="btn btn-ghost btn-sm" onClick={() => setDay(board.day_index + 1)}>后一天 →</button>
          {day !== null && <button className="btn btn-soft btn-sm" onClick={() => setDay(null)}>回到公司当前日</button>}
        </div>
      </div>

      <div className="card mb-16">
        <div className="card-title"><h2>此刻在岗（公司时钟 {board.now.now_text}）</h2></div>
        {dutyQ.data?.on_duty.length ? (
          <div className="flex gap-8 wrap">
            {dutyQ.data.on_duty.map((e) => (
              <span key={e.id} className="badge badge-green" style={{ fontSize: 13, padding: '6px 12px' }}>
                ● {e.actual_employee?.name} · {e.post_name} · {e.code}
              </span>
            ))}
          </div>
        ) : <div className="small muted">当前公司时刻没有已完成双确认且处于时段内的在岗人。</div>}
      </div>

      <div className="grid" style={{ gap: 12 }}>
        {board.entries.length === 0 && <div className="card empty">该日没有已发布责任班次</div>}
        {board.entries.map((e) => {
          const iAmExpected = e.expected.assignee_id === meId
          return (
            <div key={e.id} className="card" style={{ padding: '14px 18px' }}>
              <div className="flex-between wrap">
                <div className="flex gap-8 wrap">
                  <b className="mono" style={{ fontSize: 14 }}>{e.code}</b>
                  <span className="badge badge-blue">{e.post_name} · {e.store_name}</span>
                  {e.ongoing_now && <span className="badge badge-teal">时段进行中</span>}
                  {e.duration_min ? <span className="small muted">{fmtDuration(e.duration_min)}</span> : null}
                </div>
                <StatusBadge
                  status={e.site_status}
                  label={e.site_status === 'completed' ? '已交接·在岗' : e.site_status === 'checked_in' ? '已签到·待负责人确认' : '现场责任：待接'}
                />
              </div>
              <div className="grid grid-3 mt-12">
                <Info label="计划时段" value={e.range_text} />
                <Info label="计划预计接人（发布责任）" value={e.expected.assignee_name} sub={`责任来源 ${e.expected.source}`} />
                <Info
                  label="实际现场责任人"
                  value={e.site_status === 'completed' ? e.actual_employee?.name ?? '—' : '待接（尚未完成双方确认）'}
                  sub={e.late_minutes != null && e.late_minutes > 0 ? `签到迟到 ${e.late_minutes} 分钟` : e.checked_in_text ? `签到 ${e.checked_in_text}` : undefined}
                  warn={e.site_status !== 'completed'}
                />
              </div>
              {e.handover && (
                <div className="small muted mt-8">
                  签到坐标 {e.handover.checked_in_clock_min ?? '—'}（{e.checked_in_text ?? '未签到'}）
                  {e.handover.lead_confirmed_clock_min != null && <> · 负责人确认坐标 {e.handover.lead_confirmed_clock_min}（{e.confirmed_text}）</>}
                </div>
              )}
              <div className="flex gap-8 wrap mt-12">
                {(iAmExpected || isLead) && e.site_status === 'awaiting' && (
                  <button className="btn btn-primary btn-sm" disabled={busyId === e.id} onClick={() => checkin(e)}>
                    {busyId === e.id ? '提交中…' : iAmExpected ? '✔ 接班员工签到' : '📝 负责人代记录签到'}
                  </button>
                )}
                {isLead && e.site_status === 'checked_in' && (
                  <button className="btn btn-green btn-sm" disabled={busyId === e.id} onClick={() => confirm(e)}>
                    {busyId === e.id ? '确认中…' : '🤝 现场负责人确认实际交接'}
                  </button>
                )}
                {e.site_status === 'completed' && <span className="badge badge-green">交接双方已确认，责任已落到现场</span>}
                {!iAmExpected && !isLead && e.site_status !== 'completed' && (
                  <span className="small muted">请以预计接人账号签到，或由现场负责人陈岸（S003）代记录并确认。</span>
                )}
                <span className="small muted" style={{ marginLeft: 'auto' }}>
                  当日时间轴参考：{fmtHM(e.start_min)}–{fmtHM(e.end_min)}
                </span>
              </div>
            </div>
          )
        })}
      </div>
    </div>
  )
}

function Info({ label, value, sub, warn }: { label: string; value: string; sub?: string; warn?: boolean }) {
  return (
    <div>
      <div className="small muted-3">{label}</div>
      <div style={{ fontWeight: 650, color: warn ? 'var(--amber)' : 'var(--ink)' }}>{value}</div>
      {sub && <div className="small muted">{sub}</div>}
    </div>
  )
}
