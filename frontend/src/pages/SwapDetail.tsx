import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  api, CONSENT_LABEL, REQUEST_STATUS_LABEL, type SwapRequest,
} from '../api'
import { useAuth } from '../auth'
import { ErrorBox, IssueList, Loading, StatusBadge, useAsync, useToast } from '../components/common'
import { waitText } from '../format'

const TYPE_COLOR: Record<string, string> = {
  'swap.created': '',
  'swap.consented': 'ok',
  'swap.withdrew': 'warn',
  'swap.consents_stale': 'warn',
  'swap.approved': 'ok',
  'swap.rejected': 'bad',
  'swap.cancelled': 'warn',
}

export default function SwapDetailPage() {
  const { id } = useParams()!
  const { employee } = useAuth()
  const toast = useToast()
  const q = useAsync<SwapRequest>(() => api('GET', `/swaps/${id}`), [id])
  const [busy, setBusy] = useState('')
  const [actionError, setActionError] = useState<any>(null)
  const [note, setNote] = useState('')

  async function act(busyKey: string, path: string, body: any, label: string) {
    setBusy(busyKey); setActionError(null)
    try {
      const r = await api<SwapRequest>('POST', path, body)
      toast(label, 'success')
      setNote('')
      q.reload()
      return r
    } catch (e: any) {
      setActionError(e)
      return null
    } finally {
      setBusy('')
    }
  }

  if (q.loading) return <Loading />
  if (q.error || !q.data) return <ErrorBox error={q.error} onReload={q.reload} />
  const r = q.data
  const meId = employee?.id ?? ''
  const myConsent = r.consents.find((c) => c.employee_id === meId)
  const isSupervisor = employee?.role === 'supervisor'
  const isRequester = r.requester.id === meId
  const consulting = r.status === 'consulting'
  const involvedIds = new Set([r.orig_shift?.id, r.reverse_shift?.id].filter(Boolean) as string[])

  return (
    <div>
      <div className="page-head">
        <div>
          <div className="flex gap-8 wrap">
            <Link className="btn btn-xs btn-ghost" to="/swaps">← 返回列表</Link>
            <h1 style={{ fontSize: 20 }} className="mono">{r.code}</h1>
            <StatusBadge status={r.status} label={REQUEST_STATUS_LABEL[r.status]} />
            <span className="badge badge-violet">{r.kind === 'swap' ? '双向换班' : '单向代班'}</span>
          </div>
          <div className="sub mt-8">{r.title}</div>
        </div>
        <div className="actions">
          <span className="badge badge-blue">发起 {r.created_text}</span>
          {consulting && <span className="badge badge-amber">已等待 {waitText(r.waiting_minutes)}</span>}
          {r.decided_text && <span className="badge badge-green">办结 {r.decided_text}</span>}
        </div>
      </div>

      {actionError && <ErrorBox error={actionError} onReload={q.reload} />}

      <div className="grid" style={{ gridTemplateColumns: 'minmax(0,1.5fr) minmax(0,1fr)', gap: 16 }}>
        <div className="grid" style={{ gap: 16 }}>
          {/* 操作区 */}
          <div className="card">
            <div className="card-title"><h2>办理操作</h2><span className="hint">服务端事务保证：同意/审批/撤回串行化</span></div>

            {consulting && myConsent && (
              <div className="alert alert-info">
                你是本案受影响人（{myConsent.party_role === 'initiator' ? '发起人' : '拟接人'}），当前同意状态：
                <StatusBadge status={myConsent.status} label={CONSENT_LABEL[myConsent.status]} />
                {myConsent.decided_text && <span className="small muted">（{myConsent.decided_text}）</span>}
              </div>
            )}

            {consulting && myConsent && (
              <div className="flex gap-8 wrap">
                {myConsent.status !== 'consented' && (
                  <button className="btn btn-green" disabled={busy === 'consent'}
                    onClick={() => act('consent', `/swaps/${r.id}/consent`, { decision: 'consent', note }, '已记录你的明确同意')}>
                    {busy === 'consent' ? '提交中…' : myConsent.status === 'stale' ? '✔ 按最新范围重新同意' : '✔ 我同意承担该范围'}
                  </button>
                )}
                {myConsent.status === 'consented' && (
                  <button className="btn btn-red" disabled={busy === 'withdraw'}
                    onClick={() => act('withdraw', `/swaps/${r.id}/consent`, { decision: 'withdraw', note: note || '我撤回同意' }, '已撤回尚未生效的同意')}>
                    {busy === 'withdraw' ? '提交中…' : '↩ 撤回我的同意'}
                  </button>
                )}
                <input className="input" style={{ maxWidth: 260 }} placeholder="意见备注（可选）" value={note} onChange={(e) => setNote(e.target.value)} />
              </div>
            )}

            {consulting && isSupervisor && (
              <div className="mt-16">
                <div className="field">
                  <label>主管审查意见</label>
                  <textarea className="input" value={note} onChange={(e) => setNote(e.target.value)} placeholder="批准/拒绝原因（可选）" />
                </div>
                <div className="flex gap-8 wrap">
                  <button className="btn btn-green" disabled={busy === 'approve'}
                    onClick={() => act('approve', `/swaps/${r.id}/approve`, { note }, '批准成功：双方责任已同时更换')}>
                    {busy === 'approve' ? '复核与生效中…' : '✅ 复核通过并批准生效'}
                  </button>
                  <button className="btn btn-red" disabled={busy === 'reject'}
                    onClick={() => act('reject', `/swaps/${r.id}/reject`, { reason: note || '不符合规则或双方未达成一致' }, '已拒绝，原班责任不变')}>
                    {busy === 'reject' ? '提交中…' : '⛔ 拒绝申请'}
                  </button>
                </div>
                <div className="small muted mt-8">
                  批准门禁：① 每位受影响人状态均为「已同意」；② 同意指纹与当前交换范围一致（班次被改过会要求重新同意）；
                  ③ 按当前整周重算重叠/休息/工时/技能；④ 无新的同班争抢。任一不满足都会返回 409/422 且不产生责任变更。
                </div>
              </div>
            )}

            {consulting && (isRequester || employee?.role === 'scheduler' || isSupervisor) && (
              <div className="mt-12">
                <button className="btn btn-ghost btn-sm" disabled={busy === 'cancel'}
                  onClick={() => { if (window.confirm(`确认关闭征询中的 ${r.code}？关闭后锁定释放，原班责任不变。`))
                    act('cancel', `/swaps/${r.id}/cancel`, { reason: note || '发起人关闭' }, '申请已关闭') }}>
                  关闭 / 取消本案
                </button>
              </div>
            )}

            {!consulting && (
              <div className={`alert ${r.status === 'approved' ? 'alert-success' : 'alert-warn'} mb-0`}>
                本案已办结（{REQUEST_STATUS_LABEL[r.status]}）。
                {r.status === 'approved' && ' 双方责任已原子更换；如仍需调整实际值班，请另行发起一次更换，不能靠取消或删除记录倒回。'}
                {r.reject_reason ? ` 原因：${r.reject_reason}` : ''}
              </div>
            )}
            {!myConsent && !isSupervisor && !isRequester && (
              <div className="alert alert-info mb-0">你不是本案受影响人，可查看完整征询与追溯。</div>
            )}
          </div>

          {/* 范围 */}
          <div className="card">
            <div className="card-title"><h2>双方实际承担范围（同意依据）</h2></div>
            <div className="grid grid-2">
              {r.frozen_scopes.map((f, i) => (
                <div key={i} className="req-card" style={{ marginBottom: 0 }}>
                  <div className="flex-between">
                    <b>{f.employee_name}</b>
                    <span className={`badge ${f.action === 'bear' ? 'badge-green' : 'badge-gray'}`}>{f.action === 'bear' ? '承担' : '交出/释放'}</span>
                  </div>
                  <div className="mt-8" style={{ fontWeight: 650 }}>{f.range_text}</div>
                  <div className="small muted mt-8">{f.store_name} · {f.post_name} · 班次 {f.code}</div>
                  <div className="small muted-3 mt-8 mono">范围指纹 {f.scope_hash}</div>
                </div>
              ))}
            </div>
          </div>

          {/* 当前责任 + 锁定 */}
          <div className="card">
            <div className="card-title"><h2>当前最终责任（征询期间不变）与锁定范围</h2></div>
            <div className="table-wrap mb-12">
              <table className="tbl">
                <thead><tr><th>班次</th><th>岗位/时段</th><th>当前责任人</th><th>来源</th></tr></thead>
                <tbody>
                  {r.current_responsibility.map((c) => (
                    <tr key={c.shift_id}>
                      <td className="mono">{r.lock_shifts.find((s) => s.id === c.shift_id)?.code ?? c.shift_id}</td>
                      <td>{c.post_name} · {c.range_text}</td>
                      <td><b>{c.assignee_name}</b></td>
                      <td><span className="badge badge-blue">{c.source}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="small muted mb-8">窄范围保护协议（本系统采用）：仅锁定<b>本次交换行</b>及其投影后的<b>相邻休息依赖班</b>；
              远处无关班次可继续调整。批准时按当前整周累计分钟、两侧间隔与岗位证据重新裁决；交换行被修改会作废旧同意。</div>
            <div className="flex gap-8 wrap">
              {r.lock_shifts.map((s) => (
                <span key={s.id} className={`badge ${involvedIds.has(s.id) ? 'badge-violet' : 'tag-lock'}`}
                  title={involvedIds.has(s.id) ? '交换行' : '休息依赖'}>
                  🔒 {s.code} {involvedIds.has(s.id) ? '·交换行' : '·休息依赖'}（{s.assignee_name}）
                </span>
              ))}
            </div>
          </div>

          {/* 投影复核 */}
          <div className="card">
            <div className="card-title">
              <h2>生效投影 · 当前整周规则复核</h2>
              <StatusBadge status={r.projected.valid ? 'consented' : 'stale'} label={r.projected.valid ? '通过' : '存在阻断问题'} />
            </div>
            <IssueList issues={r.projected.issues} />
            {Object.keys(r.projected.employee_minutes).length > 0 && (
              <div className="small muted mt-12">
                受影响人投影后周分钟：
                {Object.entries(r.projected.employee_minutes).map(([eid, weeks]) => (
                  <span key={eid} className="mono badge badge-gray ml-8">
                    {r.consents.find((c) => c.employee_id === eid)?.employee_name ?? eid}：
                    {Object.entries(weeks).map(([wi, m]) => `第${wi}周 ${m}分(${(m / 60).toFixed(1)}h)`).join('，')}
                  </span>
                ))}
              </div>
            )}
          </div>
        </div>

        {/* 右栏：同意 + 时间线 */}
        <div className="grid" style={{ gap: 16, alignContent: 'start' }}>
          <div className="card">
            <div className="card-title"><h2>逐人同意</h2></div>
            {r.consents.map((c) => (
              <div key={c.id} style={{ padding: '10px 0', borderBottom: '1px dashed var(--line)' }}>
                <div className="flex-between">
                  <div>
                    <b>{c.employee_name}</b>
                    <span className="small muted ml-8">{c.party_role === 'initiator' ? '发起人' : '拟接人'}</span>
                  </div>
                  <StatusBadge status={c.status} label={CONSENT_LABEL[c.status]} />
                </div>
                <div className="small muted mt-8">{c.decided_text ?? '尚未表态'}{c.note ? ` · 备注：${c.note}` : ''}</div>
              </div>
            ))}
          </div>

          <div className="card">
            <div className="card-title"><h2>办理时间线</h2><Link className="btn btn-xs btn-ghost" to={`/trace?request=${r.id}`}>全局追溯</Link></div>
            <div className="timeline">
              {r.timeline.map((e) => (
                <div key={e.id} className={`tl-item ${TYPE_COLOR[e.type] ?? ''}`}>
                  <div className="tl-time">{e.clock_text} · {e.actor_name}</div>
                  <div className="tl-msg"><span className="tl-type">{e.type}</span>{e.message}</div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
