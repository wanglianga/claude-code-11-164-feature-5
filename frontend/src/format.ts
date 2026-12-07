// 公司时钟坐标（与后端一致：锚点 2026-12-07 周一 00:00 = 0 分钟）的前端表单辅助。

export const ANCHOR_UTC = Date.UTC(2026, 11, 7, 0, 0, 0)
export const DAY_MIN = 1440
export const WEEK_MIN = 10080
export const WEEKDAY_CN = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']

export function tmToDate(t: number): Date {
  return new Date(ANCHOR_UTC + t * 60000)
}

export function fmtHM(t: number): string {
  const d = tmToDate(t)
  return `${String(d.getUTCHours()).padStart(2, '0')}:${String(d.getUTCMinutes()).padStart(2, '0')}`
}

export function fmtMD(t: number): string {
  const d = tmToDate(t)
  return `${String(d.getUTCMonth() + 1).padStart(2, '0')}-${String(d.getUTCDate()).padStart(2, '0')}`
}

export function absDayIndex(t: number): number {
  return Math.floor(t / DAY_MIN)
}

export function dayLabel(absDay: number): string {
  return `${fmtMD(absDay * DAY_MIN)} ${WEEKDAY_CN[((absDay % 7) + 7) % 7]}`
}

export function fmtDuration(mins: number): string {
  const h = Math.floor(mins / 60)
  const m = mins % 60
  return m ? `${h}小时${m}分` : `${h}小时`
}

/** 表单：选中的绝对天序号 + 'HH:MM' -> 坐标分钟。 */
export function formTimeToMin(absDay: number, hhmm: string): number {
  const [h, m] = hhmm.split(':').map(Number)
  return absDay * DAY_MIN + h * 60 + m
}

/** 从坐标取表单需要的 { absDay, hhmm }（按起点所在日）。 */
export function minToForm(t: number): { absDay: number; hhmm: string } {
  const absDay = absDayIndex(t)
  return { absDay, hhmm: fmtHM(t) }
}

export function waitText(mins: number | null | undefined): string {
  if (mins == null) return '—'
  const days = Math.floor(mins / 1440)
  const hours = Math.floor((mins % 1440) / 60)
  const m = mins % 60
  if (days > 0) return `${days}天${hours}小时`
  if (hours > 0) return `${hours}小时${m ? `${m}分` : ''}`
  return `${m}分钟`
}

export function clockChanged() {
  window.dispatchEvent(new Event('xq:clock-changed'))
}
