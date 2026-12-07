import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  api, CONSENT_LABEL, REQUEST_STATUS_LABEL, type Catalog, type Shift, type SwapRequest, type WeekPayload,
} from '../api'
import { useAuth } from '../auth'
import { ErrorBox, Loading, Modal, StatusBadge, useAsync, useToast } from '../components/common'
import { waitText } from '../format'

export default function SwapsPage() {
  const nav = useNavigate()
  const toast = useToast()
  const { employee } = useAuth()
  const q = useAsync<{ requests: SwapRequest[] }>(() => api('GET', '/swaps'), [])
  const catQ = useAsync<Catalog>(() => api('GET', '/catalog'), [])
  const w0 = useAsync<WeekPayload>(() => api('GET', '/schedule/week?week=0'), [])
  const w1 = useAsync<WeekPayload>(() => api('GET', '/schedule/week?week=1'), [])
  const [createOpen, setCreateOpen] = useState(false)

  const allShifts = useMemo(() => {
    const m = new Map<string, Shift>()
    ;[w0.data, w1.data].forEach((w) => w?.shifts.forEach((s) => m.set(s.id, s)))
    return [...m.values()]
  }, [w0.data, w1.data])

  if (q.loading || catQ.loading) return <Loading />
  if (q.error || !q.data || !catQ.data) return <ErrorBox error={q.error ?? catQ.error} onReload={q.reload} />

  const catalog = catQ.data
  const me = employee!
  const staffLike = me.role !== 'employee'

  return (
    <div>
      <div className="page-head">
        <div>
          <h1>换班征询</h1>
          <div className="sub">
            引用原班、拟接人，双向换班还要引用“回换的另一班”，并记录双方实际承担范围。
            每位受影响人明确同意、且主管按当前整周复核通过后才能批准；生效时双方责任在同一事务内同时更换。
            征询期间原班责任不动；同意可撤回；批准后不能取消倒回，只能另办更换。
          </div>
        </div>
        <div className="actions">
          <button className="btn btn-primary" onClick={() => setCreateOpen(true)}>＋ 发起代班 / 双向换班</button>
        </div>
      </div>

      <div className="card">
        <div className="table-wrap">
          <table className="tbl">
            <thead>
              <tr><th>单号</th><th>类型</th><th>事项</th><th>状态</th><th>同意</th><th>等待</th><th>锁定</th><th></th></tr>
            </thead>
            <tbody>
              {q.data.requests.map((r) => {
                const agreed = r.consents.filter((c) => c.status === 'consented').length
                return (
                  <tr key={r.id} className="clickable" onClick={() => nav(`/swaps/${r.id}`)}>
                    <td className="mono"><b>{r.code}</b></td>
                    <td><span className="badge badge-violet">{r.kind === 'swap' ? '双向换班' : '单向代班'}</span></td>
                    <td>
                      <div>{r.title}</div>
                      <div className="small muted">{r.orig_shift?.code}{r.reverse_shift ? ` ↔ ${r.reverse_shift.code}` : ''}</div>
                    </td>
                    <td><StatusBadge status={r.status} label={REQUEST_STATUS_LABEL[r.status]} /></td>
                    <td>
                      <span className="progress-dots">
                        {r.consents.map((c) => (
                          <span key={c.id} className={`pdot ${c.status === 'consented' ? 'ok' : c.status === 'withdrawn' || c.status === 'stale' ? 'no' : 'wait'}`}
                            title={`${c.employee_name}：${CONSENT_LABEL[c.status]}`}>{c.employee_name.slice(0, 1)}</span>
                        ))}
                        <span className="small muted ml-8">{agreed}/{r.consents.length}</span>
                      </span>
                    </td>
                    <td className="nowrap small">{r.status === 'consulting' ? waitText(r.waiting_minutes) : '—'}</td>
                    <td><span className="small">{r.lock_shift_ids.length} 班</span>{r.scope_dirty && <span className="badge badge-amber ml-8">脏</span>}</td>
                    <td><button className="btn btn-xs btn-ghost">办理</button></td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
        {q.data.requests.length === 0 && <div className="empty">还没有换班申请</div>}
      </div>

      {createOpen && (
        <CreateSwapModal
          catalog={catalog}
          shifts={allShifts}
          defaultRequesterId={me.id}
          staffLike={staffLike}
          onClose={() => setCreateOpen(false)}
          onCreated={(id) => { setCreateOpen(false); q.reload(); nav(`/swaps/${id}`) }}
        />
      )}
    </div>
  )
}

// ---------------------------------------------------------------- 发起弹窗
function CreateSwapModal({ catalog, shifts, defaultRequesterId, staffLike, onClose, onCreated }: {
  catalog: Catalog
  shifts: Shift[]
  defaultRequesterId: string
  staffLike: boolean
  onClose: () => void
  onCreated: (id: string) => void
}) {
  const toast = useToast()
  const [kind, setKind] = useState<'swap' | 'delegate'>('swap')
  const [requesterId, setRequesterId] = useState(defaultRequesterId)
  const [origId, setOrigId] = useState('')
  const [replId, setReplId] = useState('')
  const [revId, setRevId] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<any>(null)

  const employees = catalog.employees.filter((e) => e.role === 'employee')
  // 已发布且有责任快照的班次（列表里 responsibility 存在）
  const publishedShifts = shifts.filter((s) => s.responsibility)
  const origOptions = publishedShifts.filter((s) => s.responsibility?.assignee_id === requesterId)
  const replShifts = publishedShifts.filter((s) => s.responsibility?.assignee_id === replId)

  async function submit() {
    setBusy(true); setErr(null)
    try {
      const body: any = {
        kind,
        orig_shift_id: origId,
        replacement_employee_id: replId,
      }
      if (staffLike) body.requester_id = requesterId
      if (kind === 'swap') body.reverse_shift_id = revId
      const r = await api<SwapRequest>('POST', '/swaps', body)
      toast(`申请 ${r.code} 已创建，进入征询`, 'success')
      onCreated(r.id)
    } catch (e: any) {
      setErr(e)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal wide title="发起换班 / 代班" onClose={onClose}
      footer={<>
        <button className="btn btn-ghost" onClick={onClose}>取消</button>
        <button className="btn btn-primary" disabled={busy || !origId || !replId || (kind === 'swap' && !revId)} onClick={submit}>
          {busy ? '提交中…' : '提交并进入征询'}
        </button>
      </>}>
      {err && <ErrorBox error={err} />}
      <div className="alert alert-info small">
        提交时服务端会按<b>当前整周</b>做预检（重叠/10h 休息/40h 跨周工时/技能覆盖）并计算窄范围锁定；
        方案不合法会直接拒绝，不会生成申请。发起人提交即对本人承担范围作出明确同意。
      </div>

      <div className="form-row">
        <div className="field">
          <label>办理类型</label>
          <div className="pill-filter" style={{ width: 'fit-content' }}>
            <button type="button" className={kind === 'swap' ? 'active' : ''} onClick={() => { setKind('swap'); setRevId('') }}>双向换班</button>
            <button type="button" className={kind === 'delegate' ? 'active' : ''} onClick={() => setKind('delegate')}>单向代班</button>
          </div>
        </div>
        {staffLike ? (
          <div className="field">
            <label>以哪位员工名义发起（原班责任人）</label>
            <select className="input" value={requesterId} onChange={(e) => { setRequesterId(e.target.value); setOrigId('') }}>
              {employees.map((e) => <option key={e.id} value={e.id}>{e.name}（{e.employee_no}）</option>)}
            </select>
          </div>
        ) : (
          <div className="field">
            <label>发起人</label>
            <input className="input" value={catalog.employees.find((e) => e.id === requesterId)?.name ?? ''} disabled />
          </div>
        )}
      </div>

      <div className="field">
        <label>原班（发起人当前承担的已发布班次）</label>
        <select className="input" value={origId} onChange={(e) => setOrigId(e.target.value)}>
          <option value="">请选择原班…</option>
          {origOptions.map((s) => <option key={s.id} value={s.id}>{s.code} · {s.range_text} · {s.post_name}</option>)}
        </select>
        {origOptions.length === 0 && <div className="small muted mt-8">该员工名下没有已发布班次；请先在排班页发布并由员工确认。</div>}
      </div>

      <div className="form-row">
        <div className="field">
          <label>拟接人</label>
          <select className="input" value={replId} onChange={(e) => { setReplId(e.target.value); setRevId('') }}>
            <option value="">请选择…</option>
            {employees.filter((e) => e.id !== requesterId).map((e) => <option key={e.id} value={e.id}>{e.name}（{e.employee_no}）</option>)}
          </select>
        </div>
        {kind === 'swap' && (
          <div className="field">
            <label>回换的另一班（拟接人当前承担）</label>
            <select className="input" value={revId} onChange={(e) => setRevId(e.target.value)}>
              <option value="">请选择回换班…</option>
              {replShifts.map((s) => <option key={s.id} value={s.id}>{s.code} · {s.range_text} · {s.post_name}</option>)}
            </select>
            {replId && replShifts.length === 0 && <div className="small muted mt-8">拟接人名下没有可回换的已发布班次。</div>}
          </div>
        )}
      </div>

      {origId && kind === 'swap' && revId && (
        <div className="alert alert-success small mb-0">
          交换范围预览：发起人将承担 <b>{publishedShifts.find((s) => s.id === revId)?.range_text}</b>（{publishedShifts.find((s) => s.id === revId)?.post_name}）；
          拟接人将承担 <b>{publishedShifts.find((s) => s.id === origId)?.range_text}</b>（{publishedShifts.find((s) => s.id === origId)?.post_name}）。
        </div>
      )}
      {origId && kind === 'delegate' && (
        <div className="alert alert-success small mb-0">
          代班范围预览：拟接人将承担 <b>{publishedShifts.find((s) => s.id === origId)?.range_text}</b>（{publishedShifts.find((s) => s.id === origId)?.post_name}）；发起人交出该班。
        </div>
      )}
    </Modal>
  )
}
