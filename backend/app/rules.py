"""排班规则引擎（虚构门店规则，不是对真实劳动法规的推断）。

规则全部基于服务端整数分钟坐标，对“候选有效班表”做整周判断：
1. 同一人不可实际承担重叠班（区间左闭右开，端点相接不算重叠）；
2. 同一人相邻班之间至少休息 10 小时（按绝对坐标排序后的相邻对）；
3. 公司周从周一 00:00 起，每人计划总工时 ≤ 40 小时；跨周班按与各周的相交分钟分别计；
4. 岗位技能的有效期必须覆盖整个接班时段 [start, end)。

换班审批时传入“把换班效果投影之后的整份班表”，因此检查的是当前整周累计、
两侧间隔与岗位证据，而不是只比较被交换的两行。
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable

from .timeutil import REST_MIN, WEEK_CAP_MIN, WEEK_MIN, week_index

# 问题代码（前端与验证脚本依赖这些稳定标识）
OVERLAP = "OVERLAP"
REST_TOO_SHORT = "REST_TOO_SHORT"
WEEK_HOURS_EXCEEDED = "WEEK_HOURS_EXCEEDED"
SKILL_MISSING = "SKILL_MISSING"
SKILL_EXPIRED_MIDSHIFT = "SKILL_EXPIRED_MIDSHIFT"
SKILL_NOT_YET_VALID = "SKILL_NOT_YET_VALID"
BAD_INTERVAL = "BAD_INTERVAL"


def _issue(code: str, message: str, **facts: Any) -> dict[str, Any]:
    return {"code": code, "severity": "error", "message": message, "facts": facts}


def project_assignments(
    shifts: Iterable[dict[str, Any]], changes: dict[str, str]
) -> list[dict[str, Any]]:
    """返回应用 {shift_id: new_assignee_id} 后的班次副本（不改原数据）。"""
    out = []
    for s in shifts:
        s2 = dict(s)
        if s["id"] in changes:
            s2["assignee_id"] = changes[s["id"]]
        out.append(s2)
    return out


def week_minutes_by_employee(shifts: Iterable[dict[str, Any]]) -> dict[str, dict[int, int]]:
    """每人每个公司周的相交分钟数。"""
    result: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    for s in shifts:
        start, end = int(s["start_min"]), int(s["end_min"])
        if end <= start:
            continue
        wi0, wi1 = week_index(start), week_index(end - 1)
        for wi in range(wi0, wi1 + 1):
            ws, we = wi * WEEK_MIN, (wi + 1) * WEEK_MIN
            overlap = max(0, min(end, we) - max(start, ws))
            if overlap:
                result[s["assignee_id"]][wi] += overlap
    return {e: dict(w) for e, w in result.items()}


def shift_week_split(start: int, end: int) -> list[dict[str, int]]:
    """一个跨周班在各公司周的相交分钟。"""
    out = []
    for wi in range(week_index(start), week_index(end - 1) + 1):
        ws, we = wi * WEEK_MIN, (wi + 1) * WEEK_MIN
        mins = max(0, min(end, we) - max(start, ws))
        if mins:
            out.append({"week_index": wi, "minutes": mins})
    return out


def validate_schedule(
    shifts: list[dict[str, Any]],
    skills: list[dict[str, Any]] | None = None,
    *,
    employee_names: dict[str, str] | None = None,
    post_names: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """对整份候选班表运行全部规则，返回问题列表（空列表 = 通过）。"""
    skills = skills or []
    employee_names = employee_names or {}
    post_names = post_names or {}
    issues: list[dict[str, Any]] = []

    def ename(eid: str) -> str:
        return employee_names.get(eid, eid)

    def pname(pid: str) -> str:
        return post_names.get(pid, pid)

    # 技能索引：(employee_id, post_id) -> [skill, ...]
    skill_index: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for sk in skills:
        skill_index[(sk["employee_id"], sk["post_id"])].append(sk)

    by_employee: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for s in shifts:
        start, end = int(s["start_min"]), int(s["end_min"])
        if end <= start:
            issues.append(_issue(
                BAD_INTERVAL,
                f"班次 {s.get('code') or s['id']} 起止时间非法（end<=start）",
                shift_id=s["id"], code=s.get("code"), start_min=start, end_min=end,
            ))
            continue
        by_employee[s["assignee_id"]].append(s)

    # 规则 1 + 2：重叠与相邻休息
    for emp_id, emp_shifts in by_employee.items():
        ordered = sorted(emp_shifts, key=lambda x: (int(x["start_min"]), int(x["end_min"])))
        # 重叠（O(n^2)，门店数据量很小；语义严格按左闭右开）
        for i in range(len(ordered)):
            a = ordered[i]
            for j in range(i + 1, len(ordered)):
                b = ordered[j]
                a_s, a_e = int(a["start_min"]), int(a["end_min"])
                b_s, b_e = int(b["start_min"]), int(b["end_min"])
                if max(a_s, b_s) < min(a_e, b_e):
                    issues.append(_issue(
                        OVERLAP,
                        f"{ename(emp_id)} 的班次 {a.get('code') or a['id']} 与 "
                        f"{b.get('code') or b['id']} 时间重叠",
                        employee_id=emp_id, employee_name=ename(emp_id),
                        shift_id=a["id"], other_shift_id=b["id"],
                        shift_code=a.get("code"), other_shift_code=b.get("code"),
                        start_min=max(a_s, b_s), end_min=min(a_e, b_e),
                    ))
        # 相邻休息（排序后相邻对；端点相接 gap=0 但不构成重叠，休息仍不足）
        for prev, nxt in zip(ordered, ordered[1:]):
            gap = int(nxt["start_min"]) - int(prev["end_min"])
            if gap < REST_MIN:
                issues.append(_issue(
                    REST_TOO_SHORT,
                    f"{ename(emp_id)} 相邻班 {prev.get('code') or prev['id']} → "
                    f"{nxt.get('code') or nxt['id']} 间隔仅 {gap} 分钟，"
                    f"不足 10 小时（{REST_MIN} 分钟）",
                    employee_id=emp_id, employee_name=ename(emp_id),
                    shift_id=prev["id"], next_shift_id=nxt["id"],
                    shift_code=prev.get("code"), next_shift_code=nxt.get("code"),
                    gap_minutes=gap, required_minutes=REST_MIN,
                    prev_end=prev["end_min"], next_start=nxt["start_min"],
                ))

    # 规则 3：跨周工时
    minutes_map = week_minutes_by_employee(shifts)
    for emp_id, weeks in minutes_map.items():
        for wi, mins in weeks.items():
            if mins > WEEK_CAP_MIN:
                issues.append(_issue(
                    WEEK_HOURS_EXCEEDED,
                    f"{ename(emp_id)} 第 {wi} 个公司周计划工时 {mins / 60:.1f} 小时，"
                    f"超过 40 小时上限（{WEEK_CAP_MIN // 60} 小时）",
                    employee_id=emp_id, employee_name=ename(emp_id),
                    week_index=wi, minutes=mins, limit_minutes=WEEK_CAP_MIN,
                    excess_minutes=mins - WEEK_CAP_MIN,
                ))

    # 规则 4：岗位技能覆盖整个接班时段
    for s in shifts:
        start, end = int(s["start_min"]), int(s["end_min"])
        if end <= start:
            continue
        key = (s["assignee_id"], s["post_id"])
        rows = skill_index.get(key, [])
        covered = any(
            int(sk["valid_from_min"]) <= start
            and (sk.get("valid_to_min") is None or int(sk["valid_to_min"]) >= end)
            for sk in rows
        )
        if covered:
            continue
        base = {
            "shift_id": s["id"], "shift_code": s.get("code"),
            "employee_id": s["assignee_id"], "employee_name": ename(s["assignee_id"]),
            "post_id": s["post_id"], "post_name": pname(s["post_id"]),
            "start_min": start, "end_min": end,
        }
        # 找一条“差一点覆盖”的技能给出更具体的原因
        mid_expire = [sk for sk in rows
                      if sk.get("valid_to_min") is not None
                      and int(sk["valid_from_min"]) <= start
                      and start < int(sk["valid_to_min"]) < end]
        not_yet = [sk for sk in rows if int(sk["valid_from_min"]) > start]
        if mid_expire:
            sk = max(mid_expire, key=lambda x: int(x["valid_to_min"]))
            issues.append(_issue(
                SKILL_EXPIRED_MIDSHIFT,
                f"{ename(s['assignee_id'])} 的 {pname(s['post_id'])} 技能在 "
                f"{sk['valid_to_min']} 分钟处失效，未覆盖班次 {s.get('code') or s['id']} "
                f"整个时段（{start}–{end}），资格在班中到期",
                expires_min=sk["valid_to_min"], **base,
            ))
        elif not_yet and not rows:
            issues.append(_issue(
                SKILL_NOT_YET_VALID,
                f"{ename(s['assignee_id'])} 的 {pname(s['post_id'])} 技能尚未生效",
                valid_from_min=min(int(sk["valid_from_min"]) for sk in not_yet), **base,
            ))
        elif rows:
            sk = rows[0]
            issues.append(_issue(
                SKILL_MISSING,
                f"{ename(s['assignee_id'])} 的 {pname(s['post_id'])} 技能有效期"
                f"（{sk['valid_from_min']}–{sk.get('valid_to_min') or '∞'}）"
                f"不能覆盖班次 {s.get('code') or s['id']}（{start}–{end}）",
                **base,
            ))
        else:
            issues.append(_issue(
                SKILL_MISSING,
                f"{ename(s['assignee_id'])} 不具备 {pname(s['post_id'])} 岗位技能，"
                f"不能承担班次 {s.get('code') or s['id']}",
                **base,
            ))

    # 稳定排序：按代码再按 code
    issues.sort(key=lambda i: (i["code"], str(i.get("facts", {}).get("shift_id") or "")))
    return issues


def summarize(issues: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for i in issues:
        counts[i["code"]] += 1
    return dict(counts)
