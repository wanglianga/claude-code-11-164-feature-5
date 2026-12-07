import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { NavLink, useNavigate } from 'react-router-dom'
import { api, ROLE_LABEL, type Clock } from '../api'
import { useAuth } from '../auth'
import { useToast } from './common'
import { clockChanged } from '../format'

const NAV = [
  { to: '/', label: '总览', end: true },
  { to: '/schedule', label: '排班编辑' },
  { to: '/commitments', label: '个人承诺' },
  { to: '/my-availability', label: '我的可用时间' },
  { to: '/candidate-inquiries', label: '候选征询', roles: ['scheduler', 'supervisor'] },
  { to: '/swaps', label: '换班征询' },
  { to: '/review', label: '主管审查' },
  { to: '/site', label: '现场接班' },
  { to: '/trace', label: '办理追溯' },
]

function ClockPill() {
  const [clock, setClock] = useState<Clock | null>(null)
  const toast = useToast()
  const { employee } = useAuth()
  const [setDay, setSetDay] = useState(1)
  const [setHM, setSetHM] = useState('22:30')
  const canSet = employee?.role === 'scheduler' || employee?.role === 'supervisor'

  const reload = useCallback(async () => {
    try { setClock(await api<Clock>('GET', '/clock')) } catch { /* 布局时钟静默 */ }
  }, [])

  useEffect(() => {
    reload()
    const on = () => reload()
    window.addEventListener('xq:clock-changed', on)
    return () => window.removeEventListener('xq:clock-changed', on)
  }, [reload])

  async function advance(payload: { minutes?: number; hours?: number; days?: number }, label: string) {
    try {
      const c = await api<Clock>('POST', '/clock/advance', payload)
      setClock(c)
      clockChanged()
      toast(`公司时钟已推进：${c.now_text}（${label}）`, 'success')
    } catch (e: any) {
      toast(e?.message ?? '时钟推进失败', 'error')
    }
  }

  async function setTo() {
    const [h, m] = setHM.split(':').map(Number)
    const nowMin = setDay * 1440 + h * 60 + m
    try {
      const c = await api<Clock>('POST', '/clock/set', { now_min: nowMin })
      setClock(c)
      clockChanged()
      toast(`公司时钟已设置为 ${c.now_full}`, 'success')
    } catch (e: any) {
      toast(e?.message ?? '时钟设置失败（仅排班员/主管）', 'error')
    }
  }

  return (
    <div className="clock-pill" title="虚构公司时钟（整数分钟坐标，锚点 2026-12-07 周一 00:00）">
      <div><b>{clock?.now_text ?? '—'}</b> · 第{clock?.week_index ?? 0}周</div>
      <div className="clock-adv">
        <button onClick={() => advance({ hours: 1 }, '+1小时')}>+1时</button>
        <button onClick={() => advance({ hours: 2 }, '+2小时')}>+2时</button>
        <button onClick={() => advance({ days: 1 }, '+1天')}>+1天</button>
      </div>
      {canSet && (
        <div className="clock-set">
          <select value={setDay} onChange={(e) => setSetDay(Number(e.target.value))} title="演示周内日期">
            {['周一', '周二', '周三', '周四', '周五', '周六', '周日'].map((d, i) => <option key={d} value={i}>{d}</option>)}
          </select>
          <input type="time" value={setHM} onChange={(e) => setSetHM(e.target.value)} />
          <button onClick={setTo} title="直接设置公司时钟">设置</button>
        </div>
      )}
    </div>
  )
}

export default function Layout({ children }: { children: ReactNode }) {
  const { employee, logout } = useAuth()
  const nav = useNavigate()
  const toast = useToast()

  function doLogout() {
    logout()
    toast('已退出登录', 'info')
    nav('/login')
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-logo">🏪</div>
          <div>
            星桥门店 · 排班换班
            <small>SCHEDULE &amp; SHIFT SWAP</small>
          </div>
        </div>
        <nav className="nav">
          {NAV.filter((n) => !('roles' in n) || (n.roles as string[]).includes(employee?.role ?? '')).map((n) => (
            <NavLink key={n.to} to={n.to} end={n.end} className={({ isActive }) => (isActive ? 'active' : '')}>
              {n.label}
            </NavLink>
          ))}
        </nav>
        <div className="top-right">
          <ClockPill />
          <div className="user-chip">
            <div className="avatar">{employee?.name?.slice(0, 1) ?? '?'}</div>
            <div className="meta">
              <b>{employee?.name}</b>
              <span>{employee ? ROLE_LABEL[employee.role] : ''} · {employee?.employee_no}</span>
            </div>
          </div>
          <button className="icon-btn" onClick={doLogout}>退出</button>
        </div>
      </header>
      <main className="page">{children}</main>
      <footer style={{ textAlign: 'center', color: 'var(--ink-3)', fontSize: 12, padding: '0 20px 26px' }}>
        虚构门店教学演示 · 时间为服务端整数分钟（左闭右开）· 重叠 / 10h 休息 / 40h 跨周工时 / 技能覆盖均为题目自定义规则，不代表真实劳动法规
      </footer>
    </div>
  )
}
