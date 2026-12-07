import { useMemo, useState } from 'react'
import {
  api, DIFF_STAGE_LABEL, INQUIRY_STATUS_LABEL, type Catalog, type Inquiry,
  type PublishDiff, type StaffBoard,
} from '../api'
import { useAuth } from '../auth'
import { clockChanged, dayLabel, fmtHM, formTimeToMin, minToForm, waitText } from '../format'
import { ErrorBox, Loading, Modal, StatusBadge, useAsync, useToast } from '../components/common'

type Tab = 'board' | 'inquiries' | 'diff' | 'protocol'

export default function CandidateInquiriesPage() {
  const { employee } = useAuth()
  const toast = useToast()
  const isStaff = employee?.role === 'scheduler' || employee?.role === 'supervisor'
  const [week, setWeek] = useState(1)
  const [tab, setTab] = useState<Tab>('board')
  const [createOpen, setCreateOpen] = useState(false)
  const boardQ = useAsync<StaffBoard>(() => api('GET', `/availability/staff/week/${week}`), [week])
  const catQ = useAsync<Catalog>(() => api('GET', '/catalog'), [])
  const diffQ = useAsync<PublishDiff>(() => api('GET', `/availability/publish-diff/${week}`), [week, tab])

  const days = useMemo(() => Array.from({ length: 7 }, (_, d) => week * 7 + d), [week])

  async function showcase() {
    try {
      const r = await api('POST', '/demo/availability-showcase', {})
      clockChanged()
      toast(`剧本已编排：${r.steps.length} 个场景，隐私泄露检查=${r.privacy_leak_found.length === 0 ? '通过' : '失败'}`, 'success')
      boardQ.reload(); diffQ.reload()
    } catch (e: any) {
      toast(e?.detail?.message ?? e.message ?? '剧本加载失败', 'error')
    }
  }

  if (!isStaff) {
    return <div className="alert alert-error">该页面仅排班员/主管可用；员工请使用「我的可用时间」页面。</div>
  }
  if (boardQ.loading || catQ.loading) return <Loading text="加载候选征询看板…" />
  if (boardQ.error || !boardQ.data || !catQ.data) {
    return <ErrorBox error={boardQ.error ?? catQ.error} onReload={boardQ.reload} />
  }
  const board = boardQ.data
  const catalog = catQ.data
  const allInquiries = board.employees.flatMap((e) => e.inquiries)
  const totalPending = allInquiries.filter((i) => i.status === 'pending').length
  const totalWaiting = allInquiries.filter((i) => i.status === 'pending')
    .reduce((acc, i) => acc + (i.waiting_minutes ?? 0), 0)
  const awaitingConfirm = diffQ.data?.rows.filter((r) =>
    ['draft_awaiting_confirmation', 'confirmed_awaiting_publish'].includes(r.stage)).length ?? 0

  return (
    <div>
      <div className="page-head">
        <div>
          <h1>新周可用时间征集 · 候选试排与逐班征询</h1>
          <div className="sub">
            断言协议：你只能就<b>具体候选班（门店+岗位+起止）</b>逐班征询，员工返回“可接/不可接”断言及有效期。
            你看不到员工的私人事项与完整空档；未答复保持<b>未知</b>，既不是同意也不是拒绝。
            “可接”仅表示可考虑，正式班仍走本人承诺、工时休息核查与发布。
          </div>
        </div>
        <div className="actions">
          <div className="pill-filter">
            <button className={week === 0 ? 'active' : ''} onClick={() => setWeek(0)}>演示周</button>
            <button className={week === 1 ? 'active' : ''} onClick={() => setWeek(1)}>新周（第1周）</button>
          </div>
          <button className="btn btn-soft" onClick={showcase}>▶ 加载可用征集剧本</button>
          <button className="btn btn-primary" onClick={() => setCreateOpen(true)}>＋ 发起候选征询</button>
        </div>
      </div>

      <div className="grid grid-4" style={{ marginBottom: 16 }}>
        <div className="card stat accent-brand"><span className="num">{allInquiries.length}</span><span className="label">本周候选征询单</span></div>
        <div className="card stat accent-amber"><span className="num">{totalPending}</span><span className="label">待答复（未知，非拒绝）</span></div>
        <div className="card stat accent-green"><span className="num">{allInquiries.filter((i) => i.status === 'accepted').length}</span><span className="label">已取得“可接”断言</span></div>
        <div className="card stat accent-red"><span className="num">{awaitingConfirm}</span><span className="label">仍需本人确认/发布的班</span></div>
      </div>

      <div className="pill-filter mb-12" style={{ width: 'fit-content' }}>
        <button className={tab === 'board' ? 'active' : ''} onClick={() => setTab('board')}>员工与取得的断言范围</button>
        <button className={tab === 'inquiries' ? 'active' : ''} onClick={() => setTab('inquiries')}>征询单与试排等待</button>
        <button className={tab === 'diff' ? 'active' : ''} onClick={() => setTab('diff')}>发布差异页</button>
        <button className={tab === 'protocol' ? 'active' : ''} onClick={() => setTab('protocol')}>两种表达协议对照</button>
      </div>

      {tab === 'board' && <BoardTab board={board} week={week} reload={boardQ.reload} />}
      {tab === 'inquiries' && <InquiriesTab inquiries={allInquiries} reload={boardQ.reload} />}
      {tab === 'diff' && <DiffTab data={diffQ.data} loading={diffQ.loading} />}
      {tab === 'protocol' && <ProtocolTab board={board} totalPending={totalPending} totalWaiting={totalWaiting} />}

      {createOpen && (
        <CreateInquiryModal board={board} catalog={catalog} week={week} days={days}
          onClose={() => setCreateOpen(false)}
          onCreated={() => { setCreateOpen(false); boardQ.reload(); diffQ.reload(); setTab('inquiries') }} />
      )}
    </div>
  )
}

// ---------------------------------------------------------------- 员工/断言范围
function BoardTab({ board, week, reload }: { board: StaffBoard; week: number; reload: () => void }) {
  const toast = useToast()
  async function toggleActive(empId: string, active: boolean) {
    if (!window.confirm(active ? '重新启用该账号？旧断言不会复活，须重新征询。' : '关闭账号将使其全部待答复征询转“需重询”、历史断言归档不可复用。确认？')) return
    try {
      await api('POST', `/availability/admin/employees/${empId}/active`, { active })
      toast(active ? '账号已重新启用（旧断言不复活）' : '账号已关闭，旧断言已归档，无法重放', 'success')
      reload()
    } catch (e: any) {
      toast(e?.detail?.message ?? e.message ?? '操作失败', 'error')
    }
  }

  return (
    <div className="card">
      <div className="card-title">
        <h2>员工可用声明与你实际取得的断言范围</h2>
        <span className="hint">第 {week} 公司周 · 完整空档不展示，仅展示断言覆盖的精确范围</span>
      </div>
      <div className="alert alert-info small">
        🔒 {board.privacy.notice as string}
      </div>
      <div className="grid grid-2">
        {board.employees.map((e) => (
          <div className="req-card" key={e.id}>
            <div className="flex-between wrap">
              <div className="flex gap-8 wrap">
                <b>{e.name}</b>
                <span className="small muted">{e.employee_no}</span>
                {e.active
                  ? <span className="badge badge-green">账号正常</span>
                  : <span className="badge badge-red">账号已关闭</span>}
                <StatusBadge
                  status={e.statement_status === 'active' ? 'confirmed' : e.statement_status === 'withdrawn' ? 'withdrawn' : 'draft'}
                  label={e.statement_status === 'active'
                    ? `已交声明（${e.window_count} 段，区间内容不向你展示）`
                    : e.statement_status === 'withdrawn' ? '声明已撤回' : '未交声明'} />
              </div>
              <button className="btn btn-xs btn-ghost" onClick={() => toggleActive(e.id, !e.active)}>
                {e.active ? '关闭账号（演示重放防护）' : '重新启用'}
              </button>
            </div>
            <div className="small muted mt-8">
              待答复 {e.inquiry_stats.pending ?? 0}（超时 {e.inquiry_stats.overdue ?? 0}）·
              可接 {e.inquiry_stats.accepted ?? 0} · 不可接 {e.inquiry_stats.declined ?? 0} ·
              需重询 {e.inquiry_stats.superseded ?? 0}
            </div>
            <div className="mt-12">
              <div className="small muted" style={{ marginBottom: 6 }}>实际取得的有效断言范围（未问过的空档不在此列）：</div>
              {e.obtained_ranges.length === 0 && <div className="small" style={{ color: 'var(--ink-3)' }}>尚无有效断言——不能推定该员工何时可排</div>}
              {e.obtained_ranges.map((r, i) => (
                <div className="chain-step" key={i}>
                  <StatusBadge status={r.decision === 'accept' ? 'confirmed' : 'withdrawn'}
                    label={r.decision === 'accept' ? '可接' : '不可接'} />
                  <span><b>{r.range_text}</b> · {r.store_name} · {r.post_name} · 有效至 {r.valid_to_text}</span>
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

// ---------------------------------------------------------------- 征询单
function InquiriesTab({ inquiries, reload }: { inquiries: Inquiry[]; reload: () => void }) {
  const toast = useToast()
  const [busy, setBusy] = useState('')

  async function toDraft(iq: Inquiry) {
    setBusy(iq.id)
    try {
      await api('POST', `/availability/inquiries/${iq.id}/to-draft`, {})
      toast('已落成草稿班；请通知员工在个人承诺页确认后才能发布', 'success')
      reload()
    } catch (e: any) {
      toast(e?.detail?.message ?? e.message ?? '落草稿失败', 'error')
    } finally {
      setBusy('')
    }
  }
  async function close(iq: Inquiry) {
    setBusy(iq.id)
    try {
      await api('POST', `/availability/inquiries/${iq.id}/close`, { note: 'STAFF_SHORTAGE' })
      toast('已关闭；未答复不计为员工拒绝，可转问其他已同意者或标记缺员', 'info')
      reload()
    } catch (e: any) {
      toast(e?.detail?.message ?? e.message ?? '关闭失败', 'error')
    } finally {
      setBusy('')
    }
  }

  return (
    <div className="card">
      <div className="card-title"><h2>候选征询单 · 试排等待与断言</h2><span className="hint">同精确范围重复征询自动复用仍有效断言</span></div>
      {inquiries.length === 0 && <div className="empty">本周还没有征询单</div>}
      <div className="table-wrap">
        <table className="tbl">
          <thead><tr><th>单号</th><th>员工</th><th>候选范围（门店·岗位·时段）</th><th>状态</th><th>试排等待/剩余</th><th>断言</th><th>操作</th></tr></thead>
          <tbody>
            {inquiries.map((iq) => (
              <tr key={iq.id}>
                <td className="mono"><b>{iq.code}</b>{iq.reused && <div className="badge badge-violet mt-8">断言复用</div>}</td>
                <td>{iq.employee_name}<div className="small muted">{iq.employee_no}{!iq.employee_active && ' · 已关闭'}</div></td>
                <td className="nowrap">
                  <div>{iq.range_text}</div>
                  <div className="small muted">{iq.store_name} · {iq.post_name}</div>
                </td>
                <td><StatusBadge status={iq.status === 'pending' && iq.overdue ? 'expired' : iq.status}
                  label={INQUIRY_STATUS_LABEL[iq.status]} />
                  {iq.linked_shift && <div className="small muted mt-8">草稿 {iq.linked_shift.code}</div>}
                </td>
                <td className="small nowrap">
                  {iq.status === 'pending'
                    ? <>已等 {waitText(iq.waiting_minutes)}<br />剩余 {waitText(iq.remaining_minutes)}</>
                    : '—'}
                </td>
                <td className="small">
                  {iq.assertion
                    ? <><b>{iq.assertion.decision_text}</b>
                      <div className={iq.assertion.active ? 'badge badge-green' : 'badge badge-red'}>
                        {iq.assertion.active ? `有效至 ${iq.assertion.valid_to_text}` : iq.assertion.void_reason_text}
                      </div></>
                    : <span className="muted">无断言（未知）</span>}
                </td>
                <td>
                  <div className="flex gap-8" style={{ flexWrap: 'wrap' }}>
                    {iq.status === 'accepted' && !iq.linked_shift && (
                      <button className="btn btn-xs btn-green" disabled={busy === iq.id} onClick={() => toDraft(iq)}>落草稿班</button>
                    )}
                    {['pending', 'expired', 'superseded'].includes(iq.status) && (
                      <button className="btn btn-xs btn-ghost" disabled={busy === iq.id} onClick={() => close(iq)}>关闭/标记缺员</button>
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------- 发布差异
function DiffTab({ data, loading }: { data: PublishDiff | null; loading: boolean }) {
  if (loading) return <Loading />
  if (!data) return <div className="empty">无数据</div>
  const order = ['waiting_reply', 'asserted_awaiting_draft', 'draft_awaiting_confirmation',
    'confirmed_awaiting_publish', 'published', 'declined', 'expired', 'superseded', 'closed']
  const rows = [...data.rows].sort((a, b) => order.indexOf(a.stage) - order.indexOf(b.stage))
  return (
    <div className="card">
      <div className="card-title">
        <h2>征询 → 草稿 → 本人承诺 → 正式发布 差异页</h2>
        <span className="hint">断言“可接”不等于员工已答应上某班</span>
      </div>
      {rows.length === 0 && <div className="empty">本周暂无征询记录</div>}
      <div className="table-wrap">
        <table className="tbl">
          <thead><tr><th>征询单</th><th>员工</th><th>范围</th><th>当前阶段</th><th>草稿班</th><th>本人承诺</th><th>正式责任</th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.inquiry.id}>
                <td className="mono">{r.inquiry.code}</td>
                <td>{r.inquiry.employee_name}</td>
                <td className="small nowrap">{r.inquiry.range_text}<div className="muted">{r.inquiry.store_name} · {r.inquiry.post_name}</div></td>
                <td><StatusBadge
                  status={['published', 'confirmed_awaiting_publish'].includes(r.stage) ? 'confirmed'
                    : r.stage === 'declined' ? 'withdrawn' : r.stage === 'waiting_reply' || r.stage === 'expired' ? 'consulting' : 'stale'}
                  label={DIFF_STAGE_LABEL[r.stage] ?? r.stage} /></td>
                <td className="small">{r.shift ? `${r.shift.code}（${r.shift.status === 'published' ? '已发布' : '草稿'}）` : '—'}</td>
                <td className="small">{r.commitment
                  ? (r.commitment.scope_matches ? <span className="badge badge-green">已确认最新范围</span>
                    : <span className="badge badge-amber">承诺已失效待重认</span>)
                  : <span className="muted">未承诺</span>}</td>
                <td className="small">{r.responsibility
                  ? <span className="badge badge-blue">{r.responsibility.source} · {r.responsibility.published_text}</span>
                  : <span className="muted">未发布</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="alert alert-warn small mt-12">
        已发布班不会因员工修改私人日历而消失：声明撤回/更正只使未生效断言失效；已发布责任的调整必须另发换班/调整申请。
      </div>
    </div>
  )
}

// ---------------------------------------------------------------- 协议对照（用实时数据，不只是少一张表）
function ProtocolTab({ board, totalPending, totalWaiting }: { board: StaffBoard; totalPending: number; totalWaiting: number }) {
  const accepted = board.employees.flatMap((e) => e.inquiries.filter((i) => i.status === 'accepted'))
  const sampleA = board.employees.find((e) => e.id === 'emp-a')
  return (
    <div className="grid grid-2">
      <div className="card">
        <div className="card-title"><h2>方式一：整区间一次交出</h2><span className="hint">本系统未采用</span></div>
        <div className="alert alert-info small">
          员工一次性交出本周全部允许区间（样例：周二 09–13、周四 13–17 两段）。排班员可在本地反复试不同起止，
          三个候选（周二 9–11、周二 11–13、周四 13–15）即时可核，无需往返等待。
        </div>
        <div className="small">代价：主管看得到许多<b>从未实际排班的空档</b>，私人生活暴露面大；
          系统当前看板刻意不渲染这些完整区间，仅保留“声明已交/段数”这一事实。</div>
        {sampleA && (
          <div className="mt-12">
            <div className="small muted">若采用整区间方式，此刻本应展示 {sampleA.window_count} 段完整空档；
              当前接口对主管只返回：</div>
            <div className="badge badge-gray mt-8">声明状态={sampleA.statement_status}，段数={sampleA.window_count}（区间内容已隐藏）</div>
          </div>
        )}
      </div>
      <div className="card">
        <div className="card-title"><h2>方式二：逐班断言征询（本系统采用）</h2><span className="hint">隐私最小化</span></div>
        <div className="alert alert-success small">
          主管只发具体候选班，员工在答复窗口内明确答可接/不可接；样例三次串行征询，每次 30 分钟答复窗口，
          理论总等待 90 分钟，但主管<b>不知道任何从未问过的空档</b>，也不能从“9–11 可接”擅自推到“11–13 可接”。
        </div>
        <div className="table-wrap">
          <table className="tbl">
            <thead><tr><th>指标（当前实时数据）</th><th>数值</th></tr></thead>
            <tbody>
              <tr><td>本周征询单总数</td><td className="mono">{board.employees.reduce((n, e) => n + Object.values(e.inquiry_stats).reduce((a, b) => a + b, 0) - (e.inquiry_stats.overdue ?? 0), 0)}</td></tr>
              <tr><td>待答复（未知）</td><td className="mono">{totalPending}</td></tr>
              <tr><td>累计试排等待</td><td className="mono">{waitText(totalWaiting)}</td></tr>
              <tr><td>已取得可接断言</td><td className="mono">{accepted.length}</td></tr>
              <tr><td>主管可见的完整空档</td><td><span className="badge badge-green">0 段（仅断言精确范围）</span></td></tr>
            </tbody>
          </table>
        </div>
        <div className="small muted mt-8">
          重复征询同一精确范围自动复用仍有效断言（零等待）；修改门店、岗位或任一端点即生成新指纹，必须重新征询。
        </div>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------- 发起征询弹窗
function CreateInquiryModal({ board, catalog, week, days, onClose, onCreated }: {
  board: StaffBoard; catalog: Catalog; week: number; days: number[]
  onClose: () => void; onCreated: () => void
}) {
  const toast = useToast()
  const employees = catalog.employees.filter((e) => e.role === 'employee')
  const [employeeId, setEmployeeId] = useState(employees[0]?.id ?? '')
  const [storeId, setStoreId] = useState(board.stores[0]?.id ?? '')
  const storePosts = board.posts.filter((p) => p.store_id === storeId)
  const [postId, setPostId] = useState(storePosts[0]?.id ?? '')
  const [absDay, setAbsDay] = useState(days[0])
  const [start, setStart] = useState('09:00')
  const [end, setEnd] = useState('11:00')
  const [windowMin, setWindowMin] = useState(30)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<any>(null)

  async function submit() {
    let s = formTimeToMin(absDay, start)
    let e = formTimeToMin(absDay, end)
    if (e <= s) e += 1440
    setBusy(true); setErr(null)
    try {
      const r = await api<Inquiry>('POST', '/availability/inquiries', {
        employee_id: employeeId, week_index: week, store_id: storeId, post_id: postId,
        start_min: s, end_min: e, reply_window_min: windowMin,
      })
      toast(r.reused ? '同精确范围断言仍有效，已直接复用（零等待）' : `征询 ${r.code} 已发起，等待员工答复`, 'success')
      onCreated()
    } catch (ex: any) {
      setErr(ex)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal wide title="发起逐班候选征询" onClose={onClose}
      footer={<><button className="btn btn-ghost" onClick={onClose}>取消</button>
        <button className="btn btn-primary" disabled={busy} onClick={submit}>{busy ? '提交中…' : '发起征询'}</button></>}>
      {err && <ErrorBox error={err} />}
      <div className="alert alert-info small">
        服务端预检：技能有效期须覆盖整个候选时段、10 小时休息、40 小时周工时、无重叠；不满足会直接拒绝。
        员工未交声明或长期不答复时，候选保持未知——请转问其他已同意者或明确标记缺员。
      </div>
      <div className="form-row">
        <div className="field"><label>征询员工</label>
          <select className="input" value={employeeId} onChange={(e) => setEmployeeId(e.target.value)}>
            {employees.map((e) => <option key={e.id} value={e.id}>{e.name}（{e.employee_no}）</option>)}
          </select>
        </div>
        <div className="field"><label>答复窗口（分钟）</label>
          <input className="input" type="number" min={1} max={1440} value={windowMin}
            onChange={(e) => setWindowMin(Number(e.target.value))} />
        </div>
      </div>
      <div className="form-row">
        <div className="field"><label>门店</label>
          <select className="input" value={storeId} onChange={(e) => {
            setStoreId(e.target.value)
            const ps = board.posts.filter((p) => p.store_id === e.target.value)
            setPostId(ps[0]?.id ?? '')
          }}>
            {board.stores.map((s) => <option key={s.id} value={s.id}>{s.name}（{s.code}）</option>)}
          </select>
        </div>
        <div className="field"><label>岗位</label>
          <select className="input" value={postId} onChange={(e) => setPostId(e.target.value)}>
            {storePosts.map((p) => <option key={p.id} value={p.id}>{p.name}（{p.code}）</option>)}
          </select>
        </div>
      </div>
      <div className="form-row-3">
        <div className="field"><label>日期</label>
          <select className="input" value={absDay} onChange={(e) => setAbsDay(Number(e.target.value))}>
            {days.map((d) => <option key={d} value={d}>{dayLabel(d)}</option>)}
          </select>
        </div>
        <div className="field"><label>候选开始</label><input className="input" type="time" value={start} onChange={(e) => setStart(e.target.value)} /></div>
        <div className="field"><label>候选结束（早于开始按跨午夜）</label><input className="input" type="time" value={end} onChange={(e) => setEnd(e.target.value)} /></div>
      </div>
      <div className="small muted">
        预览坐标：{formTimeToMin(absDay, start)} – {formTimeToMin(absDay, end) <= formTimeToMin(absDay, start)
          ? formTimeToMin(absDay, end) + 1440 : formTimeToMin(absDay, end)}
        （{dayLabel(absDay)} {fmtHM(formTimeToMin(absDay, start))} 起）
      </div>
    </Modal>
  )
}
