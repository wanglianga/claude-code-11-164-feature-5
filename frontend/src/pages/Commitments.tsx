import { useState } from 'react'
import { api, type Shift } from '../api'
import { useAuth } from '../auth'
import { ErrorBox, Loading, StatusBadge, useAsync, useToast } from '../components/common'
import { fmtDuration } from '../format'

interface MyCommitments {
  employee: { id: string; name: string; role: string }
  shifts: Shift[]
}

export default function CommitmentsPage() {
  const { employee } = useAuth()
  const toast = useToast()
  const q = useAsync<MyCommitments>(() => api('GET', '/commitments/me'), [])
  const [busyId, setBusyId] = useState<string>('')

  async function confirm(s: Shift) {
    setBusyId(s.id)
    try {
      await api('POST', `/commitments/${s.id}/confirm`, { note: '我确认具体门店、岗位与时段' })
      toast(`已确认承诺：${s.code} ${s.range_text}`, 'success')
      q.reload()
    } catch (e: any) {
      toast(e?.detail?.message ?? e.message ?? '确认失败', 'error')
    } finally {
      setBusyId('')
    }
  }

  if (q.loading) return <Loading />
  if (q.error || !q.data) return <ErrorBox error={q.error} onReload={q.reload} />

  const shifts = q.data.shifts
  const confirmed = shifts.filter((s) => s.commitment?.status === 'confirmed' && s.commitment.scope_matches)
  const pending = shifts.filter((s) => !(s.commitment?.status === 'confirmed' && s.commitment.scope_matches))

  return (
    <div>
      <div className="page-head">
        <div>
          <h1>我的班次 · 个人承诺</h1>
          <div className="sub">
            请逐班核对<b>具体门店、岗位与起止时段</b>后确认。确认是排班正式发布的前提；
            若排班员之后修改了范围，旧承诺自动失效，需要重新确认。换班批准生效后，新承担的班次会带「换班生效」承诺出现在这里。
            当前身份：<b>{employee?.name}</b>（{employee?.employee_no}）。
          </div>
        </div>
        <div className="actions">
          <span className="badge badge-green">已确认 {confirmed.length}</span>
          <span className="badge badge-amber">待确认/待更新 {pending.length}</span>
        </div>
      </div>

      <div className="card mb-16">
        <div className="card-title"><h2>待处理承诺</h2></div>
        {pending.length === 0 && <div className="empty">🎉 你名下所有班次的范围均已确认</div>}
        <div className="grid grid-2">
          {pending.map((s) => (
            <ShiftCommitCard key={s.id} s={s} busy={busyId === s.id} onConfirm={() => confirm(s)} />
          ))}
        </div>
      </div>

      <div className="card">
        <div className="card-title"><h2>已确认的班次</h2><span className="hint">按开始时间排序</span></div>
        {confirmed.length === 0 && <div className="empty">暂无已确认班次</div>}
        <div className="grid grid-2">
          {confirmed.map((s) => (
            <ShiftCommitCard key={s.id} s={s} busy={busyId === s.id} onConfirm={() => confirm(s)} />
          ))}
        </div>
      </div>
    </div>
  )
}

function ShiftCommitCard({ s, busy, onConfirm }: { s: Shift; busy: boolean; onConfirm: () => void }) {
  const stale = s.commitment && (!s.commitment.scope_matches || s.commitment.status !== 'confirmed')
  return (
    <div className="req-card" style={{ marginBottom: 0 }}>
      <div className="flex-between wrap">
        <div className="flex gap-8">
          <b className="mono">{s.code}</b>
          <StatusBadge status={s.status} label={s.status === 'published' ? '已发布' : '草稿'} />
          {s.commitment?.source === 'swap' && <span className="badge badge-violet">换班生效</span>}
        </div>
        <span className="small muted">{fmtDuration(s.duration_min)}</span>
      </div>
      <div className="mt-8" style={{ fontSize: 14, fontWeight: 650 }}>{s.range_text}</div>
      <div className="small muted mt-8">{s.store_name} · {s.post_name} · 工号 {s.assignee_no}</div>
      <div className="flex-between wrap mt-12">
        <div className="small">
          {s.commitment ? (
            stale
              ? <span className="badge badge-amber">范围已变更，旧确认失效（{s.commitment.confirmed_text}）</span>
              : <span className="badge badge-green">已于 {s.commitment.confirmed_text} 确认</span>
          ) : (
            <span className="badge badge-gray">尚未确认</span>
          )}
        </div>
        <button className="btn btn-primary btn-sm" disabled={busy} onClick={onConfirm}>
          {busy ? '提交中…' : stale || !s.commitment ? '✔ 确认该班次范围' : '重新确认'}
        </button>
      </div>
    </div>
  )
}
