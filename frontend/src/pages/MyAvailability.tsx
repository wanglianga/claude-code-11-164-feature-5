import { useMemo, useState } from 'react'
import {
  api, INQUIRY_STATUS_LABEL, type AvailabilityWindow, type MyAvailabilityPage,
} from '../api'
import { useAuth } from '../auth'
import { ErrorBox, Loading, Modal, StatusBadge, useAsync, useToast } from '../components/common'
import { dayLabel, fmtDuration, fmtHM, formTimeToMin, minToForm, waitText } from '../format'

interface WindowForm { absDay: number; start: string; end: string }

export default function MyAvailabilityPage() {
  const { employee } = useAuth()
  const toast = useToast()
  const [week, setWeek] = useState(1)
  const q = useAsync<MyAvailabilityPage>(() => api('GET', `/availability/me/week/${week}`), [week])
  const [eventOpen, setEventOpen] = useState(false)
  const [stmtOpen, setStmtOpen] = useState(false)
  const [busyId, setBusyId] = useState('')

  const days = useMemo(() => Array.from({ length: 7 }, (_, d) => week * 7 + d), [week])

  async function reply(iqId: string, decision: 'accept' | 'decline') {
    setBusyId(iqId)
    try {
      await api('POST', `/availability/inquiries/${iqId}/reply`, { decision, note: '' })
      toast(decision === 'accept' ? '已断言：该候选班可接（仍不等于正式承诺）' : '已断言：该候选班不可接', 'success')
      q.reload()
    } catch (e: any) {
      toast(e?.detail?.message ?? e.message ?? '答复失败', 'error')
    } finally {
      setBusyId('')
    }
  }

  async function withdraw() {
    if (!window.confirm('撤回本周可用声明后，未生效的“可接”断言将全部失效，待答复征询需重新征询。确认撤回？')) return
    try {
      await api('POST', `/availability/me/statements/${week}/withdraw`, { note: '' })
      toast('已撤回本周可用声明', 'success')
      q.reload()
    } catch (e: any) {
      toast(e?.detail?.message ?? e.message ?? '撤回失败', 'error')
    }
  }

  if (q.loading) return <Loading text="加载本人可用时间页面…" />
  if (q.error || !q.data) return <ErrorBox error={q.error} onReload={q.reload} />
  const d = q.data

  return (
    <div>
      <div className="page-head">
        <div>
          <h1>我的可用时间 · 私人受限页</h1>
          <div className="sub">
            在本页登记<b>私人不可排事项</b>并交出本周<b>允许排班区间</b>。排班员只会收到逐班征询与你的可接/不可接断言，
            <b>私人事项的原因、标题与具体事件从不离开本页</b>；“可接”只表示可考虑，正式班仍需你本人确认后才发布。
            当前身份：<b>{employee?.name}</b>（{employee?.employee_no}）。
          </div>
        </div>
        <div className="actions">
          <div className="pill-filter">
            <button className={week === 0 ? 'active' : ''} onClick={() => setWeek(0)}>演示周</button>
            <button className={week === 1 ? 'active' : ''} onClick={() => setWeek(1)}>新周（第1周）</button>
          </div>
        </div>
      </div>

      <div className="alert alert-info">
        🔒 隐私边界：主管侧接口不返回本页的私人事项、声明备注，也不返回你交出但从未被征询的空档；
        他们只能看到针对具体候选班的断言及其有效期。
      </div>

      <div className="grid grid-2">
        {/* 私人不可排事项 */}
        <div className="card">
          <div className="card-title">
            <h2>私人不可排事项（仅本人可见）</h2>
            <button className="btn btn-primary btn-sm" onClick={() => setEventOpen(true)}>＋ 登记事项</button>
          </div>
          {d.private_events.length === 0 && <div className="empty">本周尚未登记私人事项</div>}
          {d.private_events.map((ev) => (
            <div className="req-card" key={ev.id} style={{ marginBottom: 10 }}>
              <div className="flex-between wrap">
                <b>🔒 {ev.title}</b>
                <PrivateEventActions eventId={ev.id} onChanged={q.reload} />
              </div>
              <div className="small muted mt-8">{ev.range_text}</div>
              {ev.detail_text && <div className="small muted mt-8">{ev.detail_text}</div>}
            </div>
          ))}
        </div>

        {/* 可用声明 */}
        <div className="card">
          <div className="card-title">
            <h2>本周允许排班区间（可用声明）</h2>
            <div className="flex gap-8">
              {d.statement?.status === 'active' &&
                <button className="btn btn-red btn-sm" onClick={withdraw}>撤回本周声明</button>}
              <button className="btn btn-primary btn-sm" onClick={() => setStmtOpen(true)}>
                {d.statement ? '更正声明（旧断言按依据失效）' : '提交可用声明'}
              </button>
            </div>
          </div>
          {!d.statement && <div className="empty">尚未提交声明；提交后排班员才能就本周候选班征询你</div>}
          {d.statement && (
            <>
              <div className="flex gap-8 wrap mb-12">
                <StatusBadge status={d.statement.status === 'active' ? 'confirmed' : 'withdrawn'}
                  label={d.statement.status === 'active' ? '当前有效' : '已撤回'} />
                <span className="small muted">提交于 {d.statement.submitted_text}</span>
                {d.statement.withdrawn_text && <span className="small muted">撤回于 {d.statement.withdrawn_text}</span>}
              </div>
              {d.statement.windows.map((w, i) => (
                <div className="chain-step" key={w.id ?? i}>
                  <span className="badge badge-teal">允许区间</span>
                  <span><b>{w.range_text}</b> · {fmtDuration(w.duration_min ?? 0)}</span>
                </div>
              ))}
              <div className="small muted mt-12">
                更正声明后：未正式接受的旧“可接”断言立即失效，主管收到的是“需重新征询”，不会看到你的私人理由；
                已正式发布的班责任保留，不会被私人日历修改自动删除。
              </div>
            </>
          )}
        </div>
      </div>

      {/* 收到的逐班征询 */}
      <div className="card mt-16">
        <div className="card-title">
          <h2>收到的候选班征询（逐班断言）</h2>
          <span className="hint">未答复永远是“未知”，不会被当作同意；每次换时段/门店/岗位都是新征询</span>
        </div>
        {d.inquiries.length === 0 && <div className="empty">本周还没有收到征询</div>}
        <div className="grid grid-2">
          {d.inquiries.map((iq) => {
            const canReply = iq.status === 'pending' && !iq.overdue
            return (
              <div className="req-card" key={iq.id}>
                <div className="flex-between wrap">
                  <div className="flex gap-8 wrap">
                    <b className="mono">{iq.code}</b>
                    <StatusBadge status={iq.status === 'pending' ? (iq.overdue ? 'expired' : 'consulting') : iq.status}
                      label={INQUIRY_STATUS_LABEL[iq.status]} />
                    {iq.reused && <span className="badge badge-violet">复用有效断言</span>}
                  </div>
                  <span className="small muted">
                    {iq.status === 'pending'
                      ? (iq.overdue ? '答复时限已过（保持未知）' : `剩余 ${waitText(iq.remaining_minutes)}`)
                      : `已于 ${iq.decided_text ?? '—'}`}
                  </span>
                </div>
                <div className="mt-8" style={{ fontWeight: 650 }}>{iq.range_text}</div>
                <div className="small muted mt-8">{iq.store_name} · {iq.post_name} · 答复截止 {iq.reply_deadline_text}</div>
                {iq.conflict_hints && iq.conflict_hints.length > 0 && (
                  <div className="mt-8">
                    {iq.conflict_hints.map((h, i) => (
                      <div key={i} className={`alert ${h.level === 'block' ? 'alert-error' : 'alert-warn'} mb-0`}
                        style={{ marginBottom: 6, padding: '6px 10px' }}>
                        {h.level === 'block' ? '⛔' : '⚠️'} {h.message}
                      </div>
                    ))}
                  </div>
                )}
                {iq.assertion && (
                  <div className="small mt-8">
                    你的断言：<b>{iq.assertion.decision_text}</b>
                    {iq.assertion.active
                      ? <span className="badge badge-green ml-12">有效至 {iq.assertion.valid_to_text}</span>
                      : <span className="badge badge-red ml-12">已失效：{iq.assertion.void_reason_text}</span>}
                  </div>
                )}
                {canReply && (
                  <div className="flex gap-8 mt-12">
                    <button className="btn btn-green btn-sm" disabled={busyId === iq.id} onClick={() => reply(iq.id, 'accept')}>
                      {busyId === iq.id ? '提交中…' : '✔ 明确答：可接'}
                    </button>
                    <button className="btn btn-red btn-sm" disabled={busyId === iq.id} onClick={() => reply(iq.id, 'decline')}>
                      ✘ 明确答：不可接
                    </button>
                  </div>
                )}
                {iq.status === 'pending' && iq.overdue && (
                  <div className="small mt-12" style={{ color: 'var(--amber)' }}>
                    答复窗口已关闭；该候选保持未知，若排班员仍需要会重新发起征询。
                  </div>
                )}
              </div>
            )
          })}
        </div>
      </div>

      {/* 我的断言历史 */}
      <div className="card mt-16">
        <div className="card-title"><h2>我的断言记录与有效期</h2><span className="hint">同精确范围重复征询可复用仍有效断言</span></div>
        {d.assertions.length === 0 && <div className="empty">暂无断言</div>}
        <div className="table-wrap">
          <table className="tbl">
            <thead><tr><th>候选范围</th><th>门店/岗位</th><th>断言</th><th>有效期至</th><th>状态</th></tr></thead>
            <tbody>
              {d.assertions.map((a) => (
                <tr key={a.id}>
                  <td className="nowrap">{a.range_text}</td>
                  <td>{a.store_name} · {a.post_name}</td>
                  <td><StatusBadge status={a.decision === 'accept' ? 'confirmed' : 'withdrawn'} label={a.decision_text} /></td>
                  <td className="small">{a.valid_to_text}</td>
                  <td>
                    {a.active
                      ? <span className="badge badge-green">有效</span>
                      : <span className="badge badge-red" title={a.void_reason_text}>已归档（{a.void_reason_text}）</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {eventOpen && <PrivateEventModal week={week} days={days} onClose={() => setEventOpen(false)} onSaved={() => { setEventOpen(false); q.reload() }} />}
      {stmtOpen && (
        <StatementModal week={week} days={days} initial={d.statement?.windows ?? []}
          onClose={() => setStmtOpen(false)} onSaved={() => { setStmtOpen(false); q.reload() }} />
      )}
    </div>
  )
}

// ---------------------------------------------------------------- 私人事项弹窗
function PrivateEventModal({ week, days, onClose, onSaved }: {
  week: number; days: number[]; onClose: () => void; onSaved: () => void
}) {
  const toast = useToast()
  const [absDay, setAbsDay] = useState(days[0])
  const [start, setStart] = useState('09:00')
  const [end, setEnd] = useState('11:00')
  const [title, setTitle] = useState('')
  const [detail, setDetail] = useState('')
  const [busy, setBusy] = useState(false)

  async function save() {
    if (!title.trim()) { toast('请填写事项标题（仅本人可见）', 'error'); return }
    let s = formTimeToMin(absDay, start)
    let e = formTimeToMin(absDay, end)
    if (e <= s) e += 1440 // 跨午夜
    setBusy(true)
    try {
      await api('POST', '/availability/me/private-events', {
        week_index: week, title: title.trim(), detail_text: detail, start_min: s, end_min: e,
      })
      toast('私人事项已登记', 'success')
      onSaved()
    } catch (err: any) {
      toast(err?.detail?.message ?? err.message ?? '保存失败', 'error')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal title="登记私人不可排事项" onClose={onClose}
      footer={<><button className="btn btn-ghost" onClick={onClose}>取消</button>
        <button className="btn btn-primary" disabled={busy} onClick={save}>{busy ? '提交中…' : '保存（仅本人可见）'}</button></>}>
      <div className="field"><label>事项标题</label>
        <input className="input" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="如：照护家人 / 参加课程" maxLength={80} />
      </div>
      <div className="field"><label>详情（可选，不会返回主管）</label>
        <textarea className="input" value={detail} onChange={(e) => setDetail(e.target.value)} maxLength={400} />
      </div>
      <div className="form-row-3">
        <div className="field"><label>日期</label>
          <select className="input" value={absDay} onChange={(e) => setAbsDay(Number(e.target.value))}>
            {days.map((d) => <option key={d} value={d}>{dayLabel(d)}</option>)}
          </select>
        </div>
        <div className="field"><label>开始</label><input className="input" type="time" value={start} onChange={(e) => setStart(e.target.value)} /></div>
        <div className="field"><label>结束（早于开始按跨午夜）</label><input className="input" type="time" value={end} onChange={(e) => setEnd(e.target.value)} /></div>
      </div>
    </Modal>
  )
}

function PrivateEventActions({ eventId, onChanged }: { eventId: string; onChanged: () => void }) {
  async function del() {
    if (!window.confirm('确认删除该私人事项？')) return
    await api('DELETE', `/availability/me/private-events/${eventId}`)
    onChanged()
  }
  return <button className="btn btn-xs btn-ghost" onClick={del}>删除</button>
}

// ---------------------------------------------------------------- 可用声明弹窗
function StatementModal({ week, days, initial, onClose, onSaved }: {
  week: number; days: number[]; initial: AvailabilityWindow[]
  onClose: () => void; onSaved: () => void
}) {
  const toast = useToast()
  const [rows, setRows] = useState<WindowForm[]>(
    initial.length
      ? initial.map((w) => ({ absDay: minToForm(w.start_min).absDay, start: fmtHM(w.start_min), end: fmtHM(w.end_min) }))
      : [{ absDay: days[0], start: '09:00', end: '13:00' }]
  )
  const [busy, setBusy] = useState(false)

  function update(i: number, patch: Partial<WindowForm>) {
    setRows((rs) => rs.map((r, idx) => (idx === i ? { ...r, ...patch } : r)))
  }

  async function save() {
    const windows = rows.map((r) => {
      let s = formTimeToMin(r.absDay, r.start)
      let e = formTimeToMin(r.absDay, r.end)
      if (e <= s) e += 1440
      return { start_min: s, end_min: e }
    })
    setBusy(true)
    try {
      await api('POST', '/availability/me/statements', { week_index: week, windows, note: '' })
      toast('可用声明已提交；主管只能就具体候选班征询你', 'success')
      onSaved()
    } catch (err: any) {
      toast(err?.detail?.message ?? err.message ?? '提交失败', 'error')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal wide title={initial.length ? '更正本周可用声明' : '提交本周可用声明'} onClose={onClose}
      footer={<><button className="btn btn-ghost" onClick={onClose}>取消</button>
        <button className="btn btn-primary" disabled={busy} onClick={save}>{busy ? '提交中…' : '交出允许区间'}</button></>}>
      <div className="alert alert-warn small">
        更正会使基于旧声明、尚未正式接受的“可接”断言失效，相关征询单回到“需重新征询”；主管只会看到中性提示，看不到原因。
        区间不能互相重叠；跨午夜仍属同一公司周，跨公司周请拆两段。
      </div>
      {rows.map((r, i) => (
        <div className="form-row-3" key={i}>
          <div className="field"><label>日期</label>
            <select className="input" value={r.absDay} onChange={(e) => update(i, { absDay: Number(e.target.value) })}>
              {days.map((d) => <option key={d} value={d}>{dayLabel(d)}</option>)}
            </select>
          </div>
          <div className="field"><label>允许开始</label>
            <input className="input" type="time" value={r.start} onChange={(e) => update(i, { start: e.target.value })} /></div>
          <div className="field"><label>允许结束（早于开始按跨午夜）</label>
            <input className="input" type="time" value={r.end} onChange={(e) => update(i, { end: e.target.value })} /></div>
        </div>
      ))}
      <button className="btn btn-soft btn-sm" onClick={() => setRows((rs) => [...rs, { absDay: days[0], start: '09:00', end: '12:00' }])}>
        ＋ 增加一段允许区间
      </button>
    </Modal>
  )
}
