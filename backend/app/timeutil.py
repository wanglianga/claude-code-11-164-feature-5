"""公司时钟坐标。

所有班次与时间点都以“服务端整数分钟”保存：
坐标 t = 自虚构公司周锚点 2026-12-07（周一）00:00 公司墙上时间起经过的分钟数。
锚点本身是周一 00:00，因此：
  - 每天 = 1440 分钟；
  - 公司周（周一 00:00 起）= 10080 分钟，周序号 = t // 10080；
  - 跨午夜仍是同一个班（绝对坐标连续），区间一律左闭右开 [start, end)。
前端只负责把坐标格式化成墙钟文本，业务判断全部在服务端用整数完成。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

ANCHOR = datetime(2026, 12, 7, 0, 0, tzinfo=timezone.utc)
DAY_MIN = 24 * 60
WEEK_MIN = 7 * DAY_MIN  # 10080
REST_MIN = 10 * 60  # 相邻班至少休息 10 小时
WEEK_CAP_MIN = 40 * 60  # 每人每公司周计划总工时上限 40 小时


def day_start(day_index: int) -> int:
    """第 day_index 天（0 = 锚点周一）的 00:00 坐标。"""
    return day_index * DAY_MIN


def at(day_index: int, hour: int, minute: int = 0) -> int:
    """构造某一天的 HH:MM 坐标，例如 at(1, 22, 0) = 周二 22:00。"""
    return day_start(day_index) + hour * 60 + minute


def week_index(t: int) -> int:
    return t // WEEK_MIN


def week_bounds(wi: int) -> tuple[int, int]:
    return wi * WEEK_MIN, (wi + 1) * WEEK_MIN


def fmt(t: int | None) -> str:
    """坐标 -> 'MM-DD HH:MM' 公司墙钟文本。"""
    if t is None:
        return "—"
    dt = ANCHOR + timedelta(minutes=int(t))
    return dt.strftime("%m-%d %H:%M")


def fmt_full(t: int | None) -> str:
    if t is None:
        return "—"
    dt = ANCHOR + timedelta(minutes=int(t))
    return dt.strftime("%Y-%m-%d %H:%M") + "（周" + "一二三四五六日"[dt.weekday()] + "）"


def fmt_duration(minutes: int) -> str:
    minutes = int(minutes)
    h, m = divmod(abs(minutes), 60)
    if m:
        return f"{h}小时{m}分"
    return f"{h}小时"


def day_label(day_index: int) -> str:
    return "周" + "一二三四五六日"[day_index % 7]


def range_text(start: int, end: int) -> str:
    """人类可读区间，自动标注跨午夜/跨周。"""
    s_dt = ANCHOR + timedelta(minutes=start)
    e_dt = ANCHOR + timedelta(minutes=end)
    cross_midnight = s_dt.date() != e_dt.date()
    cross_week = week_index(start) != week_index(end - 1) or week_index(start) != week_index(end)
    # 左闭右开：end 落在边界上时，结束时刻属于下一个坐标点
    parts = [f"{s_dt.strftime('%m-%d')} {s_dt.strftime('%H:%M')}",
             f"{e_dt.strftime('%m-%d')} {e_dt.strftime('%H:%M')}"]
    text = f"{parts[0]} → {parts[1]}"
    tags = []
    if cross_midnight or (end - start > DAY_MIN):
        tags.append("跨午夜")
    if week_index(start) != week_index(max(start, end - 1)):
        tags.append("跨周")
    if tags:
        text += "（" + "·".join(tags) + "）"
    return text


def time_input_to_minutes(day_index: int, hhmm: str, crosses_midnight: bool | None = None) -> int:
    """把表单里的 day 序号 + 'HH:MM' 转成坐标。

    结束时间若不晚于开始时间，按跨午夜处理（+1 天）；也可用 crosses_midnight 显式指定。
    """
    hh, mm = map(int, hhmm.split(":"))
    t = at(day_index, hh, mm)
    return t
