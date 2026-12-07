import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, REQUEST_STATUS_LABEL, type SwapRequest } from '../api'
import { useAuth } from '../auth'
import { ErrorBox, Loading, StatusBadge, useAsync, useToast } from '../components/common'
import { waitText } from '../format'

export default function ReviewPage() {
  const nav = useNavigate()
  const toast = useToast()
  const { employee } = useAuth()
  const q = useAsync<{ requests: SwapRequest[] }>(() => api('GET', '/swaps'), [])
  const [busyId, setBusyId] = useState('')
  const [errorId, setErrorId] = useState('')

  async function quickApprove(r: SwapRequest) {
    setBusyId(r.id); setErrorId('')
    try {
      await api('POST', `/swaps/${r.id}/approve`, { note: '主管在审查页快速批准' })
      toast(`${r.code} 已批准，双方责任原子更换`, 'success')
      q.reload()
    } catch (e: any) {
      setErrorId(r.id)
      toast(e?.detail?.message ?? e.message ?? '批准被拦截', 'error')
    } finally {
      setBusyId('')
    }
  }

  if (q.loading) return <Loading />
  if (q.error || !q.data) return <ErrorBox error={q.error} onReload={q.reload} />

  const consulting = q.data.requests.filter((r) => r.status === 'consulting')
  const decided = q.data.requests.filter((r) => r.status !== 'consulting')
  const isSupervisor = employee?.role === 'supervisor'

  function gates(r: SwapRequest) {
    const allConsented = r.consents.every((c) => c.status === 'consented')
    const hashOk = !r.scope_dirty && r.consents.every((c) => c.status === 'consented')
    return {
      allConsented,
      ruleOk: r.projected.valid,
      hashOk,
      ready: allConsented && r.projected.valid && hashOk,
    }
  }

  return (
    <div>
      <div className="page-head">
        <div>
          <h1>主管审查</h1>
          <div className="sub">
            审查每个征询案的同意完整性、范围指纹与<b>当前整周</b>规则复核结果。
            批准在单个数据库事务内同时更换双方责任；任何门禁不满足都会被服务端拒绝。
            {!isSupervisor && <b> 当前账号角色为 {employee?.role}，批准按钮不可用（请用 S002 周砚登录）。</b>}
          </div>
        </div>
      </div>

      <div className="card mb-16">
        <div className="card-title"><h2>待审查（{consulting.length}）</h2></div>
        {consulting.length === 0 && <div className="empty">没有征询中的申请</div>}
        {consulting.map((r) => {
          const g = gates(r)
          return (
            <div key={r.id} className="req-card">
              <div className="flex-between wrap">
                <div className="flex gap-8 wrap">
                  <b className="mono" style={{ fontSize: 15 }}>{r.code}</b>
                  <StatusBadge status={r.status} label={REQUEST_STATUS_LABEL[r.status]} />
                  <span className="badge badge-violet">{r.kind === 'swap' ? '双向换班' : '单向代班'}</span>
                  <span className="small muted">等待 {waitText(r.waiting_minutes)}</span>
                </div>
                <button className="btn btn-xs btn-ghost" onClick={() => nav(`/swaps/${r.id}`)}>打开详情/时间线 →</button>
              </div>
              <div className="mt-8" style={{ fontWeight: 600 }}>{r.title}</div>
              <div className="grid grid-3 mt-12">
                <Gate ok={g.allConsented} label={`逐人同意 ${r.consents.filter((c) => c.status === 'consented').length}/${r.consents.length}`}
                  bad={r.consents.filter((c) => c.status !== 'consented').map((c) => `${c.employee_name}:${c.status}`).join('，')} />
                <Gate ok={g.hashOk} label="同意范围指纹与当前班次一致" bad="班次范围已变更，旧同意失效需重取" />
                <Gate ok={g.ruleOk} label="整周规则复核通过" bad={r.projected.issues.map((i) => i.message).join('；')} />
              </div>
              {errorId === r.id && <div className="alert alert-error mt-12">批准被服务端拦截，请打开详情查看完整 issues / 同意状态。</div>}
              <div className="flex gap-8 mt-12">
                {isSupervisor && (
                  <button className="btn btn-green btn-sm" disabled={busyId === r.id || !g.ready}
                    title={g.ready ? '批准并原子生效' : '存在未满足门禁，请先处理'}
                    onClick={() => quickApprove(r)}>
                    {busyId === r.id ? '复核生效中…' : g.ready ? '✅ 批准生效' : '⛔ 门禁未满足'}
                  </button>
                )}
                <button className="btn btn-ghost btn-sm" onClick={() => nav(`/swaps/${r.id}`)}>
                  {isSupervisor ? '详情中批准/拒绝' : '查看详情'}
                </button>
                {!g.ruleOk && r.projected.issues.length > 0 && (
                  <span className="small" style={{ color: 'var(--red)' }}>
                    {r.projected.issues.slice(0, 2).map((i) => `[${i.code}] ${i.message}`).join(' / ')}
                  </span>
                )}
              </div>
            </div>
          )
        })}
      </div>

      <div className="card">
        <div className="card-title"><h2>已办结（{decided.length}）</h2></div>
        <div className="table-wrap">
          <table className="tbl">
            <thead><tr><th>单号</th><th>类型</th><th>事项</th><th>结果</th><th>办结时间</th><th></th></tr></thead>
            <tbody>
              {decided.map((r) => (
                <tr key={r.id} className="clickable" onClick={() => nav(`/swaps/${r.id}`)}>
                  <td className="mono"><b>{r.code}</b></td>
                  <td>{r.kind === 'swap' ? '双向' : '代班'}</td>
                  <td>{r.title}</td>
                  <td><StatusBadge status={r.status} label={REQUEST_STATUS_LABEL[r.status]} /></td>
                  <td className="small nowrap">{r.decided_text ?? '—'}</td>
                  <td><button className="btn btn-xs btn-ghost">追溯</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {decided.length === 0 && <div className="empty">暂无已办结申请</div>}
      </div>
    </div>
  )
}

function Gate({ ok, label, bad }: { ok: boolean; label: string; bad?: string }) {
  return (
    <div className={`alert ${ok ? 'alert-success' : 'alert-error'} mb-0`} style={{ padding: '9px 12px' }}>
      <div className="flex gap-8"><span>{ok ? '✅' : '⛔'}</span><b style={{ fontSize: 12.5 }}>{label}</b></div>
      {!ok && bad && <div className="small mt-8">{bad}</div>}
    </div>
  )
}
