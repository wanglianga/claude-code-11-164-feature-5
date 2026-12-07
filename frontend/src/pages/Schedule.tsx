import { useMemo, useState } from 'react'
import { api, type Catalog, type Shift, type WeekPayload } from '../api'
import { useAuth } from '../auth'
import { ErrorBox, IssueList, Loading, Modal, StatusBadge, useAsync, useToast } from '../components/common'
import { dayLabel, fmtDuration, fmtHM, formTimeToMin, minToForm } from '../format'

interface TraceData {
  shift: Shift
  history: any[]
  commitments: any[]
  handover: any
  events: any[]
}

export default function SchedulePage() {
  const { employee } = useAuth()
  const toast = useToast()
  const [week, setWeek] = useState(0)
  const [form, setForm] = useState<{ mode: 'create' } | { mode: 'edit'; shift: Shift } | null>(null)
  const [trace, setTrace] = useState<TraceData | null>(null)
  const [publishing, setPublishing] = useState(false)
  const [publishMsg, setPublishMsg] = useState<string>('')

  const weekQ = useAsync<WeekPayload>(() => api('GET', `/schedule/week?week=${week}`), [week])
  const catalogQ = useAsync<Catalog>(() => api('GET', '/catalog'), [])
  const weekData = weekQ.data
  const catalog = catalogQ.data
  const isScheduler = employee?.role === 'scheduler'

  const days = useMemo(() => Array.from({ length: 7 }, (_, d) => week * 7 + d), [week])

  async function publishConfirmed() {
    if (!weekData) return
    const ids = weekData.shifts.filter((s) => s.status === 'draft' && s.commitment?.scope_matches).map((s) => s.id)
    if (!ids.length) {
      toast('没有“当前承担人已确认最新范围”的草稿班次可发布；请先让员工在「个人承诺」确认', 'info')
      return
    }
    setPublishing(true); setPublishMsg('')
    try {
      const r = await api('POST', '/schedule/publish', { shift_ids: ids })
      const skipped = r.skipped ?? []
      toast(`发布完成：${r.published.length} 个班次${skipped.length ? `，${skipped.length} 个跳过` : ''}`,
        r.published.length ? 'success' : 'error')
      if (skipped.length) setPublishMsg(`跳过：${skipped.map((s: any) => `${s.code}（${s.message}）`).join('；')}`)
      weekQ.reload()
    } catch (e: any) {
      toast(e?.message ?? '发布失败', 'error')
    } finally {
      setPublishing(false)
    }
  }

  async function removeShift(s: Shift) {
    if (!window.confirm(`确认删除草稿班次 ${s.code}（${s.range_text}）？已发布班次不能直接删除。`)) return
    try {
      await api('DELETE', `/schedule/shifts/${s.id}`)
      toast(`已删除草稿 ${s.code}`, 'success')
      weekQ.reload()
    } catch (e: any) {
      toast(e?.detail?.message ?? e.message ?? '删除失败', 'error')
    }
  }

  async function openTrace(s: Shift) {
    try {
      setTrace(await api<TraceData>('GET', `/schedule/shifts/${s.id}/trace`))
    } catch (e: any) {
      toast(e?.message ?? '追溯加载失败', 'error')
    }
  }

  if (weekQ.loading || catalogQ.loading) return <Loading text="加载周表与目录…" />
  if (weekQ.error || !weekData || !catalog) return <ErrorBox error={weekQ.error ?? catalogQ.error} onReload={weekQ.reload} />

  return (
    <div>
      <div className="page-head">
        <div>
          <h1>排班编辑 · 周表</h1>
          <div className="sub">
            班次以服务端整数分钟保存起止，跨午夜仍是一班、区间左闭右开。草稿不改变已发布责任；
            员工确认具体门店/岗位/时段后，排班员发布才形成正式责任。
          </div>
        </div>
        <div className="actions">
          <div className="pill-filter">
            <button className={week === 0 ? 'active' : ''} onClick={() => setWeek(0)}>演示周（12-07 起）</button>
            <button className={week === 1 ? 'active' : ''} onClick={() => setWeek(1)}>下一周</button>
          </div>
          {isScheduler && (
            <>
              <button className="btn btn-ghost" disabled={publishing} onClick={publishConfirmed}>
                {publishing ? '发布中…' : '📢 发布已确认草稿'}
              </button>
              <button className="btn btn-primary" onClick={() => setForm({ mode: 'create' })}>＋ 新建班次</button>
            </>
          )}
        </div>
      </div>

      {publishMsg && <div className="alert alert-warn">{publishMsg}</div>}

      <div className="card mb-16">
        <div className="card-title">
          <h2>规则校验（整份班表实时计算）</h2>
          <span className="hint">重叠 {weekData.issue_counts.OVERLAP ?? 0} · 休息 {weekData.issue_counts.REST_TOO_SHORT ?? 0}
            · 工时 {weekData.issue_counts.WEEK_HOURS_EXCEEDED ?? 0} · 技能 {
              (weekData.issue_counts.SKILL_MISSING ?? 0) + (weekData.issue_counts.SKILL_EXPIRED_MIDSHIFT ?? 0) + (weekData.issue_counts.SKILL_NOT_YET_VALID ?? 0)}</span>
        </div>
        <IssueList issues={weekData.issues} />
      </div>

      <div className="week-grid">
        {days.map((absDay) => {
          const colShifts = weekData.shifts
            .filter((s) => Math.floor(s.start_min / 1440) - week * 7 === ((absDay - week * 7)))
            .sort((a, b) => a.start_min - b.start_min)
          return (
            <div className="day-col" key={absDay}>
              <div className={`day-head ${absDay === Math.floor(weekData.clock.now_min / 1440) ? 'today' : ''}`}>
                <div className="wd">{dayLabel(absDay).split(' ')[1]}</div>
                <div className="dt">{dayLabel(absDay).split(' ')[0]}{absDay === Math.floor(weekData.clock.now_min / 1440) ? ' · 今天' : ''}</div>
              </div>
              {colShifts.length === 0 && <div className="small muted-3" style={{ textAlign: 'center', padding: 10 }}>无班次</div>}
              {colShifts.map((s) => (
                <div key={s.id} className={`shift-card post-${s.post_id.replace('post-', '')} ${s.status === 'draft' ? 'is-draft' : ''} ${s.issue_codes.length ? 'has-issue' : ''}`}
                  onClick={() => setForm({ mode: 'edit', shift: s })} title="点击查看/编辑">
                  <div className="sc-code">{s.code}</div>
                  <div className="sc-time">{fmtHM(s.start_min)}–{fmtHM(s.end_min)}
                    {s.end_min > (Math.floor(s.start_min / 1440) + 1) * 1440 || Math.floor(s.end_min / 1440) > Math.floor(s.start_min / 1440) ? ' 🌙' : ''}
                  </div>
                  <div className="sc-post">{s.post_name} · {fmtDuration(s.duration_min)}</div>
                  <div className="sc-emp">👤 {s.assignee_name}</div>
                  <div className="sc-tags">
                    <span className={`badge ${s.status === 'published' ? 'badge-blue' : 'badge-gray'}`}>{s.status === 'published' ? '已发布' : '草稿'}</span>
                    {s.commitment ? (
                      s.commitment.scope_matches && s.commitment.status === 'confirmed'
                        ? <span className="badge badge-green">承诺已确认</span>
                        : <span className="badge badge-amber">承诺待更新</span>
                    ) : <span className="badge badge-gray">未承诺</span>}
                    {s.issue_codes.length > 0 && <span className="badge badge-red">规则问题×{s.issue_codes.length}</span>}
                    {s.locked_by.length > 0 && <span className="badge tag-lock">🔒 {s.locked_by.map((l) => l.code).join(',')}</span>}
                  </div>
                </div>
              ))}
            </div>
          )
        })}
      </div>

      <div className="card mt-16">
        <div className="card-title"><h2>本周每人计划工时（按公司周相交分钟）</h2><span className="hint">上限 40 小时 = 2400 分钟</span></div>
        <div className="table-wrap">
          <table className="tbl">
            <thead><tr><th>员工</th><th>第{week}周分钟</th><th>小时</th><th>状态</th></tr></thead>
            <tbody>
              {catalog.employees.filter((e) => e.role === 'employee').map((e) => {
                const mins = weekData.employee_minutes[e.id]?.[String(week)] ?? 0
                return (
                  <tr key={e.id}>
                    <td><b>{e.name}</b> <span className="muted small">{e.employee_no}</span></td>
                    <td className="mono">{mins}</td>
                    <td className="mono">{(mins / 60).toFixed(1)}h</td>
                    <td>{mins > 2400 ? <StatusBadge status="stale" label="超 40h" /> : <span className="badge badge-green">合规</span>}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </div>

      {form && catalog && (
        <ShiftForm
          catalog={catalog}
          week={week}
          initial={form.mode === 'edit' ? form.shift : null}
          isScheduler={isScheduler}
          onClose={() => setForm(null)}
          onSaved={() => { setForm(null); weekQ.reload() }}
          onDelete={(s) => removeShift(s)}
          onTrace={(s) => { setForm(null); openTrace(s) }}
          currentUserId={employee?.id ?? ''}
          onConfirm={async (s) => {
            try {
              await api('POST', `/commitments/${s.id}/confirm`, {})
              toast('承诺已确认', 'success')
              weekQ.reload()
            } catch (e: any) { toast(e?.message ?? '确认失败', 'error') }
          }}
        />
      )}

      {trace && <TraceModal data={trace} onClose={() => setTrace(null)} />}
    </div>
  )
}

// ---------------------------------------------------------------- 班次表单弹窗
function ShiftForm({ catalog, week, initial, isScheduler, onClose, onSaved, onDelete, onTrace, currentUserId, onConfirm }: {
  catalog: Catalog
  week: number
  initial: Shift | null
  isScheduler: boolean
  onClose: () => void
  onSaved: () => void
  onDelete: (s: Shift) => void
  onTrace: (s: Shift) => void
  currentUserId: string
  onConfirm: (s: Shift) => void
}) {
  const empOptions = catalog.employees.filter((e) => e.role === 'employee')
  const startForm = initial ? minToForm(initial.start_min) : { absDay: week * 7, hhmm: '09:00' }
  const endHHMM = initial ? fmtHM(initial.end_min) : '17:00'
  const [absDay, setAbsDay] = useState(startForm.absDay)
  const [startHH, setStartHH] = useState(startForm.hhmm)
  const [endHH, setEndHH] = useState(endHHMM)
  const [postId, setPostId] = useState(initial?.post_id ?? catalog.posts[0]?.id ?? '')
  const [assigneeId, setAssigneeId] = useState(initial?.assignee_id ?? empOptions[0]?.id ?? '')
  const [saving, setSaving] = useState(false)
  const [err, setErr] = useState('')
  const toast = useToast()

  const dayOptions = Array.from({ length: 7 }, (_, d) => week * 7 + d)
  const isMine = initial?.assignee_id === currentUserId

  function computeRange() {
    const s = formTimeToMin(absDay, startHH)
    let e = formTimeToMin(absDay, endHH)
    if (e <= s) e += 1440 // 结束时刻不晚于开始 => 跨午夜
    return { s, e }
  }

  async function save() {
    const { s, e } = computeRange()
    setSaving(true); setErr('')
    try {
      const body = { post_id: postId, assignee_id: assigneeId, start_min: s, end_min: e }
      if (initial) {
        await api('PATCH', `/schedule/shifts/${initial.id}`, body)
        toast('班次已保存；若该班在换班征询中，相关既有同意已作废，需重新征得同意', 'success')
      } else {
        await api('POST', '/schedule/shifts', body)
        toast('草稿班次已创建，等待员工确认后发布', 'success')
      }
      onSaved()
    } catch (e: any) {
      setErr(e?.detail?.message ?? e.message ?? '保存失败')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal wide title={initial ? `班次详情 ${initial.code}` : '新建草稿班次'} onClose={onClose}
      footer={
        <>
          {initial && (
            <>
              <button className="btn btn-ghost" onClick={() => onTrace(initial)}>🔗 追溯链</button>
              {isMine && initial.commitment?.status !== 'confirmed' && (
                <button className="btn btn-soft" onClick={() => onConfirm(initial)}>✔ 确认我的承诺</button>
              )}
              {isScheduler && initial.status === 'draft' && (
                <button className="btn btn-red" onClick={() => { onDelete(initial); onClose() }}>删除草稿</button>
              )}
            </>
          )}
          <div style={{ flex: 1 }} />
          <button className="btn btn-ghost" onClick={onClose}>关闭</button>
          {isScheduler && <button className="btn btn-primary" disabled={saving} onClick={save}>{saving ? '保存中…' : '保存班次'}</button>}
        </>
      }>
      {initial && (
        <div className="flex gap-8 wrap mb-12">
          <StatusBadge status={initial.status} label={initial.status === 'published' ? '已发布责任' : '草稿（不改变已发布责任）'} />
          {initial.commitment && <StatusBadge status={initial.commitment.status}
            label={initial.commitment.scope_matches ? '员工承诺与当前范围一致' : '承诺范围已过期，需重新确认'} />}
          {initial.locked_by.map((l) => <span key={l.request_id} className="badge tag-lock">🔒 征询锁定 {l.code}</span>)}
        </div>
      )}
      {err && <div className="alert alert-error">{err}</div>}
      <div className="form-row-3">
        <div className="field">
          <label>日期（公司周内）</label>
          <select className="input" value={absDay} onChange={(e) => setAbsDay(Number(e.target.value))}>
            {dayOptions.map((d) => <option key={d} value={d}>{dayLabel(d)}</option>)}
          </select>
        </div>
        <div className="field">
          <label>开始时间（公司墙钟）</label>
          <input className="input" type="time" value={startHH} onChange={(e) => setStartHH(e.target.value)} />
        </div>
        <div className="field">
          <label>结束时间（早于开始则按跨午夜）</label>
          <input className="input" type="time" value={endHH} onChange={(e) => setEndHH(e.target.value)} />
        </div>
      </div>
      <div className="form-row">
        <div className="field">
          <label>岗位</label>
          <select className="input" value={postId} onChange={(e) => setPostId(e.target.value)}>
            {catalog.posts.map((p) => <option key={p.id} value={p.id}>{p.name}（{p.code}）</option>)}
          </select>
        </div>
        <div className="field">
          <label>承担员工</label>
          <select className="input" value={assigneeId} onChange={(e) => setAssigneeId(e.target.value)}>
            {empOptions.map((e) => <option key={e.id} value={e.id}>{e.name}（{e.employee_no}）</option>)}
          </select>
        </div>
      </div>
      <div className="alert alert-info mb-0 small">
        保存后服务端将按整数分钟复核：同人重叠、相邻班 ≥10 小时休息、公司周（周一起）累计 ≤40h（跨周按相交分钟）、
        岗位技能覆盖整个时段。已发布班次被修改后会转回草稿，旧责任快照保留至重新发布或换班生效。
      </div>
    </Modal>
  )
}

// ---------------------------------------------------------------- 追溯弹窗
function TraceModal({ data, onClose }: { data: TraceData; onClose: () => void }) {
  const { shift, history, commitments, handover, events } = data
  return (
    <Modal wide title={`办理追溯 · ${shift.code}`} onClose={onClose}
      footer={<button className="btn btn-primary" onClick={onClose}>关闭</button>}>
      <div className="kv mb-12">
        <dt>班次范围</dt><dd>{shift.range_text} · {shift.post_name} · {shift.store_name}</dd>
        <dt>当前承担</dt><dd>{shift.assignee_name}（{shift.status === 'published' ? '已发布' : '草稿'}）</dd>
        <dt>发布责任</dt><dd>{shift.responsibility ? `${shift.responsibility.assignee_name} · ${shift.responsibility.source}（${shift.responsibility.published_text}）` : '尚无责任快照'}</dd>
      </div>
      <h4 className="mt-12 mb-8">责任变更历史（assignment_history）</h4>
      {history.length === 0 && <div className="empty">无</div>}
      {history.map((h) => (
        <div className="chain-step" key={h.id}>
          <span className="badge badge-blue">{h.change_type}</span>
          <span>{h.old_employee_id ? `${h.old_employee_id} → ` : ''}<b>{h.employee_id}</b> · {h.note || h.ref_id || ''} · <span className="muted">{h.clock_min} 坐标</span></span>
        </div>
      ))}
      <h4 className="mt-16 mb-8">员工承诺</h4>
      {commitments.length === 0 && <div className="empty">无</div>}
      {commitments.map((c) => (
        <div className="chain-step" key={c.id}>
          <StatusBadge status={c.status} />
          <span>{c.employee_id} · 来源 {c.source}{c.ref_request_id ? ` · 申请 ${c.ref_request_id}` : ''} · 指纹 {c.scope_hash}</span>
        </div>
      ))}
      <h4 className="mt-16 mb-8">现场交接</h4>
      {!handover ? <div className="empty">尚未发生现场交接</div> : (
        <div className="chain-step">
          <StatusBadge status={handover.status} label={handover.status === 'completed' ? '已双确认' : '已签到待确认'} />
          <span>接人 {handover.incoming_employee_id} · 签到坐标 {handover.checked_in_clock_min} · 确认坐标 {handover.lead_confirmed_clock_min ?? '—'}</span>
        </div>
      )}
      <h4 className="mt-16 mb-8">审计事件</h4>
      <div className="timeline">
        {events.map((e) => (
          <div className={`tl-item ${e.type.includes('approved') || e.type.includes('confirmed') ? 'ok' : e.type.includes('reject') || e.type.includes('withdrew') ? 'warn' : ''}`} key={e.id}>
            <div className="tl-time">{e.clock_text} · {e.actor_name}</div>
            <div className="tl-msg"><span className="tl-type">{e.type}</span>{e.message}</div>
          </div>
        ))}
      </div>
    </Modal>
  )
}
