import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api, REQUEST_STATUS_LABEL, type Dashboard } from '../api'
import { useAuth } from '../auth'
import { ErrorBox, Loading, StatusBadge, useAsync, useToast } from '../components/common'
import { clockChanged, waitText } from '../format'

export default function DashboardPage() {
  const { employee } = useAuth()
  const toast = useToast()
  const nav = useNavigate()
  const { data, loading, error, reload } = useAsync<Dashboard>(() => api('GET', '/dashboard'), [])
  const [busy, setBusy] = useState('')

  async function demoAction(kind: 'showcase' | 'reset' | 'availability') {
    setBusy(kind)
    try {
      const r = await api('POST', `/demo/${kind === 'availability' ? 'availability-showcase' : kind}`, {})
      if (kind === 'availability') {
        toast(`可用征集剧本已编排（${r.steps.length} 个场景，隐私检查${r.privacy_leak_found.length === 0 ? '通过' : '失败'}），请到「候选征询」查看`, 'success')
      } else {
        toast(kind === 'showcase'
          ? `演示剧本已加载：${r.r1.code} 征询中（2日），${r.r2.code} 已生效`
          : '演示数据已重置为初始种子', 'success')
      }
      clockChanged()
      reload()
    } catch (e: any) {
      toast(e?.message ?? '操作失败', 'error')
    } finally {
      setBusy('')
    }
  }

  if (loading) return <Loading />
  if (error || !data) return <ErrorBox error={error} onReload={reload} />

  const isStaff = employee?.role === 'scheduler' || employee?.role === 'supervisor'

  return (
    <div>
      <div className="page-head">
        <div>
          <h1>门店运营总览</h1>
          <div className="sub">
            当前公司时间 <b className="mono">{data.clock.now_full}</b>（第 {data.clock.week_index} 个公司周，周一 00:00 起算）。
            草稿不改变已发布责任；换班须全员同意 + 主管批准后原子生效；现场交接需签到与负责人双确认。
          </div>
        </div>
        <div className="actions">
          <Link className="btn btn-ghost" to="/schedule">进入排班编辑</Link>
          <Link className="btn btn-primary" to="/swaps">发起 / 查看换班</Link>
        </div>
      </div>

      {isStaff && (
        <div className="card mt-0" style={{ marginBottom: 16, borderColor: '#c7d2fe', background: 'linear-gradient(120deg,#f5f7ff,#fff)' }}>
          <div className="flex-between wrap">
            <div>
              <h2 style={{ fontSize: 15 }}>🎬 演示剧本与数据管理</h2>
              <div className="small muted mt-8">
                一键重置并编排题目场景：A/B 周一等长班互换（双方征询跨越 2 个公司日，仍在征询）；
                A/C 周五等长班互换（窄范围锁与周一不相交，已批准生效）。随后可在排班页把周一拟接班改长到 12 小时复现 44h 拦截。
              </div>
            </div>
            <div className="flex gap-8">
              <button className="btn btn-soft" disabled={busy === 'reset'} onClick={() => demoAction('reset')}>
                {busy === 'reset' ? '重置中…' : '↺ 重置种子数据'}
              </button>
              {isStaff && (
                <button className="btn btn-soft" disabled={busy === 'availability'}
                  onClick={() => demoAction('availability')} title="新周可用时间征集断言协议剧本">
                  {busy === 'availability' ? '编排中…' : '🔒 可用时间征集剧本'}
                </button>
              )}
              <button className="btn btn-primary" disabled={busy === 'showcase'} onClick={() => demoAction('showcase')}>
                {busy === 'showcase' ? '编排中…' : '▶ 一键加载演示剧本'}
              </button>
            </div>
          </div>
        </div>
      )}

      <div className="grid grid-4" style={{ marginBottom: 16 }}>
        <div className="card stat accent-brand"><span className="num">{data.counts.published}</span><span className="label">已发布班次（草稿 {data.counts.drafts}）</span></div>
        <div className="card stat accent-amber"><span className="num">{data.counts.requests_consulting}</span><span className="label">换班征询中</span></div>
        <div className="card stat accent-green"><span className="num">{data.counts.requests_approved}</span><span className="label">已批准生效换班</span></div>
        <div className="card stat accent-red"><span className="num">{data.counts.rule_issues}</span><span className="label">当前班表规则问题（含草稿）</span></div>
      </div>

      <div className="grid grid-2">
        <div className="card">
          <div className="card-title">
            <h2>进行中的换班征询</h2>
            <Link className="btn btn-xs btn-ghost" to="/swaps">全部申请</Link>
          </div>
          {data.active_requests.length === 0 && <div className="empty">当前没有征询中的申请</div>}
          {data.active_requests.map((r) => {
            const agreed = r.consents.filter((c) => c.status === 'consented').length
            return (
              <div key={r.id} className="req-card" style={{ marginBottom: 10, cursor: 'pointer' }} onClick={() => nav(`/swaps/${r.id}`)}>
                <div className="flex-between wrap">
                  <div className="flex gap-8">
                    <b className="mono">{r.code}</b>
                    <StatusBadge status={r.status} label={REQUEST_STATUS_LABEL[r.status]} />
                    <span className="badge badge-violet">{r.kind === 'swap' ? '双向换班' : '单向代班'}</span>
                  </div>
                  <span className="small muted">已等待 {waitText(r.waiting_minutes)}</span>
                </div>
                <div className="mt-8" style={{ fontSize: 13 }}>{r.title}</div>
                <div className="flex-between wrap mt-8">
                  <div className="small muted">
                    同意进度 <b>{agreed}/{r.consents.length}</b> · 锁定 {r.lock_shift_ids.length} 个班次
                    {r.scope_dirty && <span className="badge badge-amber ml-12">计划已变更待复核</span>}
                  </div>
                  <div className="progress-dots">
                    {r.consents.map((c) => (
                      <span key={c.id} className={`pdot ${c.status === 'consented' ? 'ok' : c.status === 'withdrawn' || c.status === 'stale' ? 'no' : 'wait'}`}
                        title={`${c.employee_name}：${c.status}`}>{c.employee_name.slice(0, 1)}</span>
                    ))}
                  </div>
                </div>
              </div>
            )
          })}
        </div>

        <div className="grid" style={{ gridTemplateRows: 'auto 1fr', gap: 16 }}>
          <div className="card">
            <div className="card-title">
              <h2>当前在岗（已双确认）</h2>
              <Link className="btn btn-xs btn-ghost" to="/site">现场接班页</Link>
            </div>
            {data.on_duty.length === 0 && <div className="empty">公司时钟此刻没有已完成交接且正在时段内的在岗人</div>}
            {data.on_duty.map((e) => (
              <div key={e.id} className="flex-between" style={{ padding: '7px 0', borderBottom: '1px dashed var(--line)' }}>
                <div>
                  <b>{e.actual_employee?.name}</b> <span className="small muted">{e.post_name} · {e.code}</span>
                </div>
                <span className="badge badge-green">在岗</span>
              </div>
            ))}
          </div>
          <div className="card">
            <div className="card-title"><h2>现场责任待接</h2><span className="hint">计划预计接人不等于已在现场</span></div>
            {data.pending_handovers.length === 0 && <div className="empty">今日相交班次均已完成交接</div>}
            {data.pending_handovers.slice(0, 6).map((e) => (
              <div key={e.id} className="flex-between" style={{ padding: '7px 0', borderBottom: '1px dashed var(--line)' }}>
                <div>
                  <b>{e.expected.assignee_name}</b> <span className="small muted">{e.post_name} · {e.range_text}</span>
                </div>
                <StatusBadge status={e.site_status} label={e.site_status === 'checked_in' ? '已签到·待负责人确认' : '待接'} />
              </div>
            ))}
          </div>
        </div>
      </div>

      <div className="card mt-16">
        <div className="card-title">
          <h2>规则演示入口</h2>
          <Link className="btn btn-xs btn-ghost" to="/trace">办理追溯</Link>
        </div>
        <div className="grid grid-3">
          <div className="alert alert-info mb-0"><b>跨午夜休息</b><br />D 的 W1-TUE-NIGHT-D（周二22:00→周三06:00）与 W1-WED-EVE-D（周三16:00→周四00:00）间隔恰好 600 分钟。</div>
          <div className="alert alert-info mb-0"><b>跨周工时</b><br />E 的周日22:00→周一06:00 跨公司周，按相交分钟拆为周0=120、周1=360；E 周0 合计恰好 40h。</div>
          <div className="alert alert-warn mb-0"><b>资格中途到期</b><br />F 的 W1-EXPIRE-F 为草稿，后厨技能周三02:00 到期，无法覆盖到班末 06:00，发布被拦截。</div>
        </div>
      </div>
    </div>
  )
}
