"""业务服务层：时钟、排班编辑/发布、员工承诺、换班征询状态机、现场交接、追溯与演示剧本。

事务约定：
- 普通写操作使用请求级连接，由 deps.get_conn 的上下文在请求结束时统一提交；
- 换班的关键状态转移（创建/同意/撤回/批准/拒绝/取消）内部使用 BEGIN IMMEDIATE
  并自行提交，保证“批准 vs 撤回同刻”等并发下 SQLite 写锁串行化，绝不出现半成品。
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from . import rules
from .db import begin_immediate, init_schema, new_id, reset_database
from .deps import error
from .seed import seed_all
from .serializers import (
    audit_dict, employee_brief, load_maps, responsibility_dict, scope_hash,
    shift_dict, skill_dict, json_dumps,
)
from .timeutil import WEEK_MIN, fmt, fmt_full

# ---------------------------------------------------------------- 时钟

def get_now(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT now_min FROM clock_state WHERE id=1").fetchone()
    if row is None:
        conn.execute("INSERT INTO clock_state(id,now_min) VALUES(1,0)")
        return 0
    return int(row["now_min"])


def set_now(conn: sqlite3.Connection, now_min: int) -> int:
    now_min = max(0, int(now_min))
    conn.execute("UPDATE clock_state SET now_min=? WHERE id=1", (now_min,))
    return now_min


def advance_clock(conn: sqlite3.Connection, minutes: int = 0, hours: float = 0, days: float = 0) -> int:
    delta = int(round(minutes + hours * 60 + days * 1440))
    return set_now(conn, get_now(conn) + delta)


def clock_state(conn: sqlite3.Connection) -> dict[str, Any]:
    from .timeutil import fmt, week_index
    now = get_now(conn)
    return {
        "now_min": now,
        "now_text": fmt(now),
        "now_full": fmt_full(now),
        "week_index": week_index(now),
        "weekday": (now // 1440) % 7,
    }


# ---------------------------------------------------------------- 审计

def add_event(
    conn: sqlite3.Connection,
    *,
    type_: str,
    message: str,
    actor: dict[str, Any] | None = None,
    operation_id: str | None = None,
    request_id: str | None = None,
    shift_id: str | None = None,
    payload: dict[str, Any] | None = None,
    clock_min: int | None = None,
) -> str:
    op = operation_id or new_id("op-")
    now = clock_min if clock_min is not None else get_now(conn)
    conn.execute(
        "INSERT INTO audit_events(id,operation_id,clock_min,actor_id,actor_name,type,request_id,"
        "shift_id,message,payload_json) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (new_id("ev-"), op, now,
         actor.get("id") if actor else None,
         actor.get("name", "") if actor else "系统",
         type_, request_id, shift_id, message,
         json_dumps(payload or {})),
    )
    return op


# ---------------------------------------------------------------- 数据装配

def all_shifts(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute("SELECT * FROM shifts ORDER BY start_min")]


def all_skills(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute("SELECT * FROM skills")]


def name_maps(conn: sqlite3.Connection) -> dict[str, Any]:
    return load_maps(conn)


def issues_for_shifts(conn: sqlite3.Connection, shifts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    maps = load_maps(conn)
    return rules.validate_schedule(
        shifts, all_skills(conn),
        employee_names={k: v["name"] for k, v in maps["employees"].items()},
        post_names={k: v["name"] for k, v in maps["posts"].items()},
    )


def shift_with_refs(conn: sqlite3.Connection, row: sqlite3.Row | dict[str, Any],
                    maps: dict[str, Any] | None = None) -> dict[str, Any]:
    maps = maps or load_maps(conn)
    d = shift_dict(row, maps)
    cmt = conn.execute(
        "SELECT * FROM commitments WHERE shift_id=? AND employee_id=?",
        (d["id"], d["assignee_id"]),
    ).fetchone()
    if cmt:
        cur_hash = scope_hash(d["store_id"], d["post_id"], d["start_min"], d["end_min"])
        d["commitment"] = {
            "id": cmt["id"], "status": cmt["status"], "source": cmt["source"],
            "confirmed_clock_min": cmt["confirmed_clock_min"],
            "confirmed_text": fmt_full(cmt["confirmed_clock_min"]),
            "scope_matches": cmt["scope_hash"] == cur_hash and cmt["status"] == "confirmed",
        }
    else:
        d["commitment"] = None
    resp = conn.execute("SELECT * FROM responsibilities WHERE shift_id=?", (d["id"],)).fetchone()
    d["responsibility"] = responsibility_dict(resp, maps) if resp else None
    issue_codes = [i["code"] for i in _issues_for_shift(conn, d["id"])]
    d["issue_codes"] = sorted(set(issue_codes))
    locks = conn.execute(
        "SELECT id,code,status FROM swap_requests WHERE status='consulting'").fetchall()
    locked_by = []
    for r in locks:
        req = conn.execute("SELECT orig_shift_id,reverse_shift_id,lock_shift_ids_json FROM swap_requests WHERE id=?",
                           (r["id"],)).fetchone()
        ids = {req["orig_shift_id"]}
        if req["reverse_shift_id"]:
            ids.add(req["reverse_shift_id"])
        ids.update(json.loads(req["lock_shift_ids_json"] or "[]"))
        if d["id"] in ids:
            locked_by.append({"request_id": r["id"], "code": r["code"], "status": r["status"]})
    d["locked_by"] = locked_by
    return d


def _issues_for_shift(conn: sqlite3.Connection, shift_id: str) -> list[dict[str, Any]]:
    all_issues = issues_for_shifts(conn, all_shifts(conn))
    return [i for i in all_issues if i.get("facts", {}).get("shift_id") == shift_id]


def week_payload(conn: sqlite3.Connection, week_index: int) -> dict[str, Any]:
    start = week_index * WEEK_MIN
    end = (week_index + 1) * WEEK_MIN
    maps = load_maps(conn)
    rows = conn.execute(
        "SELECT * FROM shifts WHERE start_min < ? AND end_min > ? ORDER BY start_min",
        (end, start),
    ).fetchall()
    shifts = [shift_with_refs(conn, r, maps) for r in rows]
    issues = issues_for_shifts(conn, all_shifts(conn))
    minutes = rules.week_minutes_by_employee(all_shifts(conn))
    emp_minutes = {eid: {str(wi): mins for wi, mins in weeks.items()} for eid, weeks in minutes.items()}
    clock = clock_state(conn)
    return {
        "week_index": week_index,
        "start_min": start,
        "end_min": end,
        "clock": clock,
        "shifts": shifts,
        "issues": issues,
        "issue_counts": rules.summarize(issues),
        "employee_minutes": emp_minutes,
    }


def catalog_payload(conn: sqlite3.Connection) -> dict[str, Any]:
    maps = load_maps(conn)
    employees = []
    for eid, e in maps["employees"].items():
        skills = [skill_dict(r) for r in conn.execute(
            "SELECT * FROM skills WHERE employee_id=? ORDER BY valid_from_min", (eid,))]
        employees.append({**employee_brief(e), "skills": skills})
    return {
        "stores": [dict(r) for r in conn.execute("SELECT * FROM stores ORDER BY code")],
        "posts": [dict(r) for r in conn.execute("SELECT * FROM posts ORDER BY code")],
        "employees": employees,
        "skills": [skill_dict(r) for r in conn.execute("SELECT * FROM skills ORDER BY id")],
        "clock": clock_state(conn),
    }


# ---------------------------------------------------------------- 排班编辑与发布

def create_shift(conn: sqlite3.Connection, actor: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    start = int(body["start_min"])
    end = int(body["end_min"])
    if end <= start:
        raise error(422, "BAD_INTERVAL", "结束分钟必须晚于开始分钟（跨午夜请把结束设为次日时刻坐标）")
    post = conn.execute("SELECT * FROM posts WHERE id=?", (body["post_id"],)).fetchone()
    if not post:
        raise error(404, "POST_NOT_FOUND", "岗位不存在")
    emp = conn.execute("SELECT * FROM employees WHERE id=?", (body["assignee_id"],)).fetchone()
    if not emp:
        raise error(404, "EMPLOYEE_NOT_FOUND", "员工不存在")
    store_id = body.get("store_id") or post["store_id"]
    now = get_now(conn)
    code = f"CUSTOM-{new_id()[:6].upper()}"
    sid = new_id("sh-")
    conn.execute(
        "INSERT INTO shifts(id,code,store_id,post_id,assignee_id,start_min,end_min,status,version,"
        "created_clock_min,updated_clock_min) VALUES(?,?,?,?,?,?,?,'draft',1,?,?)",
        (sid, code, store_id, post["id"], emp["id"], start, end, now, now),
    )
    add_event(conn, type_="schedule.shift_created",
              message=f"{actor['name']} 新建草稿班次 {code}（{emp['name']} · {post['name']}）",
              actor=actor, shift_id=sid, payload={"code": code})
    row = conn.execute("SELECT * FROM shifts WHERE id=?", (sid,)).fetchone()
    maps = load_maps(conn)
    return {"shift": shift_with_refs(conn, row, maps), "issues": issues_for_shifts(conn, all_shifts(conn))}


def update_shift(conn: sqlite3.Connection, actor: dict[str, Any], shift_id: str,
                 body: dict[str, Any]) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM shifts WHERE id=?", (shift_id,)).fetchone()
    if not row:
        raise error(404, "SHIFT_NOT_FOUND", "班次不存在")
    fields = {}
    for key in ("post_id", "assignee_id", "start_min", "end_min"):
        if key in body and body[key] is not None:
            fields[key] = body[key]
    if "start_min" in fields or "end_min" in fields:
        s = int(fields.get("start_min", row["start_min"]))
        e = int(fields.get("end_min", row["end_min"]))
        if e <= s:
            raise error(422, "BAD_INTERVAL", "结束分钟必须晚于开始分钟")
        fields["start_min"], fields["end_min"] = s, e
    if "post_id" in fields and not conn.execute("SELECT 1 FROM posts WHERE id=?", (fields["post_id"],)).fetchone():
        raise error(404, "POST_NOT_FOUND", "岗位不存在")
    if "assignee_id" in fields and not conn.execute("SELECT 1 FROM employees WHERE id=?", (fields["assignee_id"],)).fetchone():
        raise error(404, "EMPLOYEE_NOT_FOUND", "员工不存在")
    if not fields:
        raise error(422, "NO_CHANGE", "没有可更新的字段")

    scope_changed = any(k in fields for k in ("post_id", "assignee_id", "start_min", "end_min"))
    now = get_now(conn)
    sets = ", ".join(f"{k}=?" for k in fields)
    params = list(fields.values())
    new_status = row["status"]
    if scope_changed and row["status"] == "published":
        # 草稿编辑不改变已发布责任：工作表转为草稿，责任快照保留旧范围直到重新发布/换班生效。
        new_status = "draft"
    conn.execute(
        f"UPDATE shifts SET {sets}, status=?, version=version+1, updated_clock_min=? WHERE id=?",
        (*params, new_status, now, shift_id),
    )

    invalidated_commitments = 0
    if scope_changed:
        cur = conn.execute("SELECT assignee_id FROM shifts WHERE id=?", (shift_id,)).fetchone()
        cur_emp = cur["assignee_id"]
        cmt = conn.execute(
            "SELECT * FROM commitments WHERE shift_id=? AND employee_id=?", (shift_id, cur_emp)
        ).fetchone()
        # 范围变化后，原承担人的确认指纹必然失效（若承担人也变了，旧承诺自然不再匹配）
        conn.execute(
            "UPDATE commitments SET status='invalidated', invalidated_clock_min=? "
            "WHERE shift_id=? AND status='confirmed'",
            (now, shift_id),
        )
        invalidated_commitments = _count_invalidated(conn, shift_id, now)

    invalidated_requests, noted_requests = _mark_requests_of_shift(conn, shift_id, scope_changed, now)

    # 关联该草稿班的候选征询：范围一变，旧断言即刻失效，必须重新征询
    inquiry_invalidated = 0
    if scope_changed:
        from . import availability
        inquiry_invalidated = availability.on_shift_scope_changed_hook(conn, shift_id, now)
    add_event(conn, type_="schedule.shift_updated",
              message=f"{actor['name']} 修改班次 {row['code']}：{json_dumps(fields)}"
                      + ("（已发布班次转为草稿，旧责任快照保留）" if new_status == "draft" and row["status"] == "published" else ""),
              actor=actor, shift_id=shift_id,
              payload={"fields": fields, "new_status": new_status,
                       "invalidated_requests": invalidated_requests, "noted_requests": noted_requests,
                       "inquiry_invalidated": inquiry_invalidated})
    new_row = conn.execute("SELECT * FROM shifts WHERE id=?", (shift_id,)).fetchone()
    return {
        "shift": shift_with_refs(conn, new_row),
        "issues": issues_for_shifts(conn, all_shifts(conn)),
        "invalidated_commitments": invalidated_commitments,
        "invalidated_requests": invalidated_requests,
        "noted_requests": noted_requests,
        "inquiry_invalidated": inquiry_invalidated,
    }


def _count_invalidated(conn: sqlite3.Connection, shift_id: str, now: int) -> int:
    # 上面的 UPDATE 已执行；用审计式计数改为查询本次失效行（status=invalidated 且时间戳=now）
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM commitments WHERE shift_id=? AND status='invalidated' AND invalidated_clock_min=?",
        (shift_id, now),
    ).fetchone()
    return int(row["c"])


def _mark_requests_of_shift(conn: sqlite3.Connection, shift_id: str, scope_changed: bool,
                             now: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """窄范围协议：班次属于某征询案的交换行 -> 旧同意全部作废需重取；
    仅属于休息依赖锁 -> 标记计划脏，批准时按最新整周复核。"""
    inv, noted = [], []
    for r in conn.execute("SELECT * FROM swap_requests WHERE status='consulting'").fetchall():
        involved = {r["orig_shift_id"]}
        if r["reverse_shift_id"]:
            involved.add(r["reverse_shift_id"])
        lock_ids = set(json.loads(r["lock_shift_ids_json"] or "[]"))
        if shift_id in involved and scope_changed:
            conn.execute(
                "UPDATE swap_consents SET status='stale' WHERE request_id=? AND status='consented'",
                (r["id"],),
            )
            conn.execute("UPDATE swap_requests SET scope_dirty=1 WHERE id=?", (r["id"],))
            inv.append({"id": r["id"], "code": r["code"],
                        "reason": "交换班次范围已变更，既有同意作废，需重新征得每位受影响人同意"})
            add_event(conn, type_="swap.consents_stale",
                      message=f"班次变更导致换班 {r['code']} 的既有同意全部失效，需重新同意",
                      request_id=r["id"], shift_id=shift_id, payload={"shift_id": shift_id})
        elif shift_id in lock_ids:
            conn.execute("UPDATE swap_requests SET scope_dirty=1 WHERE id=?", (r["id"],))
            noted.append({"id": r["id"], "code": r["code"],
                          "reason": "休息依赖班次已调整，批准时将按当前整周重新核算"})
    return inv, noted


def delete_shift(conn: sqlite3.Connection, actor: dict[str, Any], shift_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM shifts WHERE id=?", (shift_id,)).fetchone()
    if not row:
        raise error(404, "SHIFT_NOT_FOUND", "班次不存在")
    if row["status"] != "draft":
        raise error(409, "PUBLISHED_SHIFT_DELETE_BLOCKED",
                    "已发布班次不能直接删除；请通过排班调整/换班另办，或先由排班员改为草稿流程处理")
    referenced = conn.execute(
        "SELECT code FROM swap_requests WHERE orig_shift_id=? OR reverse_shift_id=?",
        (shift_id, shift_id)).fetchall()
    if referenced:
        raise error(409, "SHIFT_REFERENCED", "该班次被换班申请引用，不能删除",
                    requests=[dict(r) for r in referenced])
    conn.execute("DELETE FROM commitments WHERE shift_id=?", (shift_id,))
    from . import availability
    availability.on_shift_deleted_hook(conn, shift_id)
    conn.execute("DELETE FROM shifts WHERE id=?", (shift_id,))
    add_event(conn, type_="schedule.shift_deleted",
              message=f"{actor['name']} 删除草稿班次 {row['code']}", actor=actor, shift_id=shift_id)
    return {"ok": True, "id": shift_id}


def publish_shifts(conn: sqlite3.Connection, actor: dict[str, Any],
                   shift_ids: list[str]) -> dict[str, Any]:
    now = get_now(conn)
    op = new_id("op-")
    maps = load_maps(conn)
    targets, skipped = [], []
    for sid in shift_ids:
        sh = conn.execute("SELECT * FROM shifts WHERE id=?", (sid,)).fetchone()
        if not sh:
            raise error(404, "SHIFT_NOT_FOUND", f"班次 {sid} 不存在")
        h = scope_hash(sh["store_id"], sh["post_id"], sh["start_min"], sh["end_min"])
        cmt = conn.execute(
            "SELECT * FROM commitments WHERE shift_id=? AND employee_id=?", (sid, sh["assignee_id"])
        ).fetchone()
        if not cmt or cmt["status"] != "confirmed" or cmt["scope_hash"] != h:
            skipped.append({"shift_id": sid, "code": sh["code"],
                            "reason": "NEEDS_CONFIRMATION",
                            "message": f"{sh['code']} 的当前承担人尚未确认最新地点岗位时段"})
            continue
        targets.append(sh)
    if not targets:
        return {"published": [], "skipped": skipped, "operation_id": op, "issues": []}

    # 发布校验的候选责任层 = 已发布责任快照 + 本次目标班次的最新工作范围
    cand: list[dict[str, Any]] = []
    code_of = {r["id"]: r["code"] for r in conn.execute("SELECT id,code FROM shifts")}
    for r in conn.execute("SELECT * FROM responsibilities").fetchall():
        cand.append({
            "id": r["shift_id"], "code": code_of.get(r["shift_id"]),
            "store_id": r["store_id"], "post_id": r["post_id"],
            "assignee_id": r["assignee_id"], "start_min": r["start_min"], "end_min": r["end_min"],
        })
    target_ids = {sh["id"] for sh in targets}
    cand = [c for c in cand if c["id"] not in target_ids]
    for sh in targets:
        cand.append(dict(sh))
    issues = issues_for_shifts(conn, cand)
    blocking = [i for i in issues if i.get("facts", {}).get("shift_id") in target_ids]
    if blocking:
        raise error(422, "PUBLISH_RULE_VIOLATIONS", "待发布班次未通过排班规则校验", issues=blocking)

    published = []
    for sh in targets:
        old = conn.execute("SELECT * FROM responsibilities WHERE shift_id=?", (sh["id"],)).fetchone()
        old_emp = old["assignee_id"] if old else None
        conn.execute(
            "INSERT INTO responsibilities(shift_id,store_id,post_id,assignee_id,start_min,end_min,"
            "source,source_ref,published_clock_min) VALUES(?,?,?,?,?,?, 'publish',?,?) "
            "ON CONFLICT(shift_id) DO UPDATE SET store_id=excluded.store_id,post_id=excluded.post_id,"
            "assignee_id=excluded.assignee_id,start_min=excluded.start_min,end_min=excluded.end_min,"
            "source='publish',source_ref=excluded.source_ref,published_clock_min=excluded.published_clock_min",
            (sh["id"], sh["store_id"], sh["post_id"], sh["assignee_id"], sh["start_min"], sh["end_min"],
             op, now),
        )
        conn.execute("UPDATE shifts SET status='published', updated_clock_min=? WHERE id=?", (now, sh["id"]))
        change_type = "republish" if old else "initial_publish"
        conn.execute(
            "INSERT INTO assignment_history(id,shift_id,employee_id,old_employee_id,change_type,"
            "ref_type,ref_id,operation_id,clock_min,note) VALUES(?,?,?,?,?, 'publish',?,?,?,?)",
            (new_id("his-"), sh["id"], sh["assignee_id"], old_emp, change_type, op, op, now,
             "员工确认具体地点岗位与时段后正式发布"),
        )
        add_event(conn, type_="schedule.published",
                  message=f"{actor['name']} 发布班次 {sh['code']}（{maps['employees'][sh['assignee_id']]['name']}）",
                  actor=actor, operation_id=op, shift_id=sh["id"],
                  payload={"code": sh["code"], "change_type": change_type})
        published.append(shift_with_refs(conn, conn.execute(
            "SELECT * FROM shifts WHERE id=?", (sh["id"],)).fetchone(), maps))
    # 正式发布后归档对应征询断言（断言完成使命；已发布责任不再受私人日历变更影响）
    from . import availability
    hook = availability.on_publish_hook(conn, targets, now)
    add_event(conn, type_="availability.publish_archived", actor=actor, operation_id=op,
              message=f"本次发布归档 {hook['inquiries_closed']} 条候选征询：可接断言已转化为正式责任，"
                      "后续私人日历调整不能删除该班，须另办调整申请",
              payload=hook)
    return {"published": published, "skipped": skipped, "operation_id": op, "issues": issues}


def confirm_commitment(conn: sqlite3.Connection, actor: dict[str, Any], shift_id: str,
                      note: str = "") -> dict[str, Any]:
    sh = conn.execute("SELECT * FROM shifts WHERE id=?", (shift_id,)).fetchone()
    if not sh:
        raise error(404, "SHIFT_NOT_FOUND", "班次不存在")
    if actor["id"] != sh["assignee_id"]:
        raise error(403, "NOT_YOUR_SHIFT", "只能确认本人当前承担的班次")
    h = scope_hash(sh["store_id"], sh["post_id"], sh["start_min"], sh["end_min"])
    now = get_now(conn)
    existing = conn.execute(
        "SELECT * FROM commitments WHERE shift_id=? AND employee_id=?", (shift_id, actor["id"])
    ).fetchone()
    if existing:
        conn.execute(
            "UPDATE commitments SET scope_hash=?, status='confirmed', confirmed_clock_min=?, "
            "invalidated_clock_min=NULL, note=? WHERE id=?",
            (h, now, note, existing["id"]),
        )
        cid = existing["id"]
    else:
        cid = new_id("cmt-")
        conn.execute(
            "INSERT INTO commitments(id,shift_id,employee_id,scope_hash,status,source,confirmed_clock_min) "
            "VALUES(?,?,?,?,'confirmed','manual',?)",
            (cid, shift_id, actor["id"], h, now),
        )
    add_event(conn, type_="commitment.confirmed",
              message=f"{actor['name']} 确认承诺班次 {sh['code']} 的具体地点岗位与时段",
              actor=actor, shift_id=shift_id, payload={"scope_hash": h})
    return {"ok": True, "commitment_id": cid, "scope_hash": h,
            "shift": shift_with_refs(conn, sh)}


# ---------------------------------------------------------------- 换班：范围/锁/投影

def _next_swap_code(conn: sqlite3.Connection) -> str:
    row = conn.execute(
        "SELECT COALESCE(MAX(CAST(SUBSTR(code,5) AS INTEGER)),0) AS m FROM swap_requests"
    ).fetchone()
    return f"SW-{int(row['m']) + 1:03d}"


def _request_involved(req: sqlite3.Row | dict[str, Any]) -> set[str]:
    d = dict(req)
    ids = {d["orig_shift_id"]}
    if d.get("reverse_shift_id"):
        ids.add(d["reverse_shift_id"])
    return ids


def _bear_shift(conn: sqlite3.Connection, req: sqlite3.Row, employee_id: str):
    """返回某受影响人在本案中承担/确认的范围所对应的当前班次行。"""
    if employee_id == req["requester_id"]:
        sid = req["reverse_shift_id"] if req["kind"] == "swap" else req["orig_shift_id"]
    elif employee_id == req["replacement_employee_id"]:
        sid = req["orig_shift_id"]
    else:
        return None
    if not sid:
        return None
    return conn.execute("SELECT * FROM shifts WHERE id=?", (sid,)).fetchone()


def _candidate_shifts_for_request(conn: sqlite3.Connection, req: sqlite3.Row) -> list[dict[str, Any]]:
    """换班终判/预检的候选班表：

    - 以工作表 shifts 为当前整周事实（窄范围协议允许远处班次继续调整）；
    - 但与本案无关的纯草稿（尚未发布、也不是交换行）不构成责任，排除；
    - 交换行若刚被排班员改成长时段（会自动转为草稿），因它是本案交换范围，必须纳入；
    - 最后叠加本案的承担人变更投影。
    """
    involved = _request_involved(req)
    out = []
    for r in conn.execute("SELECT * FROM shifts").fetchall():
        d = dict(r)
        if d["status"] == "draft" and d["id"] not in involved:
            continue
        out.append(d)
    changes = {req["orig_shift_id"]: req["replacement_employee_id"]}
    if req["kind"] == "swap" and req["reverse_shift_id"]:
        changes[req["reverse_shift_id"]] = req["requester_id"]
    return rules.project_assignments(out, changes)


def _compute_lock_ids(conn: sqlite3.Connection, req_data: dict[str, Any]) -> list[str]:
    """本次班次 + 投影后两侧相邻休息依赖班。

    班表口径与终判一致：与本案无关的纯草稿不进入依赖链（它们不是已承诺责任，
    也不应因为恰好排在时间轴上而变成锁依赖）。
    """
    involved = {req_data["orig_shift_id"]}
    if req_data.get("reverse_shift_id"):
        involved.add(req_data["reverse_shift_id"])
    shifts = []
    for r in conn.execute("SELECT * FROM shifts").fetchall():
        d = dict(r)
        if d["status"] == "draft" and d["id"] not in involved:
            continue
        shifts.append(d)
    changes = {req_data["orig_shift_id"]: req_data["replacement_employee_id"]}
    involved_owner = {req_data["orig_shift_id"]: req_data["replacement_employee_id"]}
    if req_data["kind"] == "swap" and req_data.get("reverse_shift_id"):
        changes[req_data["reverse_shift_id"]] = req_data["requester_id"]
        involved_owner[req_data["reverse_shift_id"]] = req_data["requester_id"]
    projected = rules.project_assignments(shifts, changes)
    lock = set(involved)
    by_emp: dict[str, list[dict[str, Any]]] = {}
    for s in projected:
        by_emp.setdefault(s["assignee_id"], []).append(s)
    for sid, owner in involved_owner.items():
        chain = sorted(by_emp.get(owner, []), key=lambda x: x["start_min"])
        idx = next((i for i, s in enumerate(chain) if s["id"] == sid), -1)
        if idx > 0:
            lock.add(chain[idx - 1]["id"])
        if 0 <= idx + 1 < len(chain):
            lock.add(chain[idx + 1]["id"])
    return sorted(lock)


def request_detail(conn: sqlite3.Connection, req_row: sqlite3.Row | None,
                    maps: dict[str, Any] | None = None, now: int | None = None) -> dict[str, Any] | None:
    if req_row is None:
        return None
    req = dict(req_row)
    maps = maps or load_maps(conn)
    now = get_now(conn) if now is None else now
    req["_conn"] = conn  # 不序列化；仅为下面辅助
    orig = conn.execute("SELECT * FROM shifts WHERE id=?", (req["orig_shift_id"],)).fetchone()
    reverse = conn.execute("SELECT * FROM shifts WHERE id=?", (req["reverse_shift_id"],)).fetchone() if req["reverse_shift_id"] else None
    requester = maps["employees"].get(req["requester_id"])
    replacement = maps["employees"].get(req["replacement_employee_id"])
    consents = []
    for c in conn.execute("SELECT * FROM swap_consents WHERE request_id=? ORDER BY created_clock_min,id", (req["id"],)):
        cd = dict(c)
        emp = maps["employees"].get(cd["employee_id"])
        consents.append({
            "id": cd["id"], "employee_id": cd["employee_id"],
            "employee_name": emp["name"] if emp else cd["employee_id"],
            "employee_no": emp["employee_no"] if emp else None,
            "party_role": cd["party_role"], "status": cd["status"],
            "scope_hash": cd["scope_hash"], "note": cd["note"],
            "created_clock_min": cd["created_clock_min"],
            "created_text": fmt_full(cd["created_clock_min"]),
            "decided_clock_min": cd["decided_clock_min"],
            "decided_text": fmt_full(cd["decided_clock_min"]) if cd["decided_clock_min"] is not None else None,
        })
    events = [audit_dict(r) for r in conn.execute(
        "SELECT * FROM audit_events WHERE request_id=? ORDER BY clock_min,rowid", (req["id"],))]
    lock_ids = json.loads(req["lock_shift_ids_json"] or "[]")
    lock_shifts = [shift_dict(r, maps) for r in conn.execute(
        "SELECT * FROM shifts WHERE id IN ({}) ORDER BY start_min".format(",".join("?" * len(lock_ids)))
        if lock_ids else "SELECT * FROM shifts WHERE 0", lock_ids)]
    resp_rows = conn.execute(
        "SELECT * FROM responsibilities WHERE shift_id IN ({})".format(
            ",".join("?" * len(_request_involved(req)))) ,
        list(_request_involved(req))).fetchall() if _request_involved(req) else []
    current_resp = [responsibility_dict(r, maps) for r in resp_rows]

    candidate = _candidate_shifts_for_request(conn, req_row)
    issues = issues_for_shifts(conn, candidate)
    affected = {req["requester_id"], req["replacement_employee_id"]}
    blocking_issues = [i for i in issues if i.get("facts", {}).get("employee_id") in affected]
    minutes = rules.week_minutes_by_employee(candidate)
    projected_minutes = {eid: {str(wi): m for wi, m in w.items()} for eid, w in minutes.items() if eid in affected}

    frozen = json.loads(req["frozen_scope_json"] or "[]")
    created_text = fmt_full(req["created_clock_min"])
    decided_text = fmt_full(req["decided_clock_min"]) if req["decided_clock_min"] is not None else None
    out = {
        "id": req["id"], "code": req["code"], "kind": req["kind"], "status": req["status"],
        "title": req["title"], "store_id": req["store_id"],
        "requester": employee_brief(requester),
        "replacement": employee_brief(replacement),
        "orig_shift": shift_dict(orig, maps) if orig else None,
        "reverse_shift": shift_dict(reverse, maps) if reverse else None,
        "frozen_scopes": frozen,
        "consents": consents,
        "lock_shift_ids": lock_ids,
        "lock_shifts": lock_shifts,
        "current_responsibility": current_resp,
        "timeline": events,
        "projected": {
            "changes": {req["orig_shift_id"]: req["replacement_employee_id"],
                        **({req["reverse_shift_id"]: req["requester_id"]} if req["kind"] == "swap" and req["reverse_shift_id"] else {})},
            "issues": blocking_issues,
            "all_issues": issues,
            "valid": not blocking_issues,
            "employee_minutes": projected_minutes,
        },
        "scope_dirty": bool(req["scope_dirty"]),
        "created_clock_min": req["created_clock_min"], "created_text": created_text,
        "decided_clock_min": req["decided_clock_min"], "decided_text": decided_text,
        "now_min": now,
        "waiting_minutes": max(0, now - req["created_clock_min"]) if req["status"] == "consulting" else None,
        "operation_id": req["operation_id"],
        "reject_reason": req["reject_reason"],
        "approved_by": req["approved_by"],
    }
    return out


def list_requests(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM swap_requests ORDER BY created_clock_min DESC, rowid DESC").fetchall()
    maps = load_maps(conn)
    now = get_now(conn)
    return [request_detail(conn, r, maps, now) for r in rows]


# ---------------------------------------------------------------- 换班操作

def create_swap(conn: sqlite3.Connection, actor: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    """创建换班/代班申请。关键路径：立即事务 + 同班锁定 + 投影规则预检。"""
    begin_immediate(conn)
    try:
        now = get_now(conn)
        role = actor["role"]
        if role == "employee":
            requester_id = actor["id"]
            if body.get("requester_id") and body["requester_id"] != actor["id"]:
                raise error(403, "FORBIDDEN", "员工只能以本人名义发起换班")
        else:
            requester_id = body.get("requester_id") or actor["id"]
        kind = body.get("kind")
        if kind not in ("delegate", "swap"):
            raise error(422, "BAD_KIND", "kind 必须是 delegate（单向代班）或 swap（双向换班）")
        orig_id = body.get("orig_shift_id")
        repl_id = body.get("replacement_employee_id")
        if not orig_id or not repl_id:
            raise error(422, "MISSING_FIELDS", "必须提供原班与拟接人")
        orig = conn.execute("SELECT * FROM shifts WHERE id=?", (orig_id,)).fetchone()
        if not orig:
            raise error(404, "SHIFT_NOT_FOUND", "原班不存在")
        repl = conn.execute("SELECT * FROM employees WHERE id=?", (repl_id,)).fetchone()
        if not repl:
            raise error(404, "EMPLOYEE_NOT_FOUND", "拟接人不存在")
        if repl_id == requester_id:
            raise error(422, "SAME_PERSON", "拟接人不能是发起人本人")
        requester = conn.execute("SELECT * FROM employees WHERE id=?", (requester_id,)).fetchone()
        if not requester:
            raise error(404, "EMPLOYEE_NOT_FOUND", "发起人不存在")

        orig_resp = conn.execute("SELECT * FROM responsibilities WHERE shift_id=?", (orig_id,)).fetchone()
        if not orig_resp:
            raise error(409, "ORIG_NOT_PUBLISHED", "只能对已正式发布、已有责任快照的班次发起换班")
        if orig_resp["assignee_id"] != requester_id:
            raise error(403, "NOT_ORIG_OWNER",
                        f"原班当前责任人为 {orig_resp['assignee_id']}，不是发起人 {requester_id}")

        reverse = None
        if kind == "swap":
            rev_id = body.get("reverse_shift_id")
            if not rev_id:
                raise error(422, "MISSING_REVERSE", "双向换班必须提供回换的另一班")
            if rev_id == orig_id:
                raise error(422, "SAME_SHIFT", "回换班不能与原班相同")
            reverse = conn.execute("SELECT * FROM shifts WHERE id=?", (rev_id,)).fetchone()
            if not reverse:
                raise error(404, "SHIFT_NOT_FOUND", "回换班不存在")
            rev_resp = conn.execute("SELECT * FROM responsibilities WHERE shift_id=?", (rev_id,)).fetchone()
            if not rev_resp:
                raise error(409, "REVERSE_NOT_PUBLISHED", "回换班尚未正式发布")
            if rev_resp["assignee_id"] != repl_id:
                raise error(403, "REVERSE_OWNER_MISMATCH",
                            "回换班的当前责任人必须是拟接人（双方各出一班）")

        involved = {orig_id}
        if reverse:
            involved.add(reverse["id"])
        # 两申请争同一班：征询中的申请已占用交换行
        for r in conn.execute("SELECT * FROM swap_requests WHERE status='consulting'").fetchall():
            if involved & _request_involved(r):
                overlap = sorted(involved & _request_involved(r))
                raise error(409, "SHIFT_LOCKED",
                            f"所选班次已在换班征询 {r['code']} 中，不能重复发起；请等待该案通过或关闭",
                            existing_code=r["code"], existing_request_id=r["id"],
                            locked_shift_ids=overlap)

        req_data = {"orig_shift_id": orig_id, "replacement_employee_id": repl_id,
                    "kind": kind, "reverse_shift_id": reverse["id"] if reverse else None,
                    "requester_id": requester_id}
        lock_ids = _compute_lock_ids(conn, req_data)

        # 预检：按当前整周投影后的规则（与批准时同一套候选班表口径）
        candidate_shifts = []
        for r in conn.execute("SELECT * FROM shifts").fetchall():
            d = dict(r)
            if d["status"] == "draft" and d["id"] not in involved:
                continue
            candidate_shifts.append(d)
        changes = {orig_id: repl_id}
        if reverse:
            changes[reverse["id"]] = requester_id
        projected = rules.project_assignments(candidate_shifts, changes)
        maps = load_maps(conn)
        issues = rules.validate_schedule(
            projected, all_skills(conn),
            employee_names={k: v["name"] for k, v in maps["employees"].items()},
            post_names={k: v["name"] for k, v in maps["posts"].items()})
        affected = {requester_id, repl_id}
        blocking = [i for i in issues if i.get("facts", {}).get("employee_id") in affected]
        if blocking:
            raise error(422, "PREFLIGHT_RULE_VIOLATIONS",
                        "换班方案在当前整周规则下不满足（重叠/休息/工时/技能），不能发起",
                        issues=blocking)

        code = _next_swap_code(conn)
        req_id = new_id("sw-")
        op = new_id("op-")
        title = f"{requester['name']} 与 {repl['name']} 的{'双向换班' if kind == 'swap' else '单向代班'}"
        frozen = []
        # 发起人确认的范围：swap 为回换班；delegate 为交出原班
        init_shift = reverse if kind == "swap" else orig
        frozen.append({
            "employee_id": requester_id, "employee_name": requester["name"],
            "role": "initiator", "action": "bear" if kind == "swap" else "release",
            "shift_id": init_shift["id"], "code": init_shift["code"],
            "post_name": maps["posts"][init_shift["post_id"]]["name"],
            "store_name": maps["stores"][init_shift["store_id"]]["name"],
            "start_min": init_shift["start_min"], "end_min": init_shift["end_min"],
            "range_text": shift_dict(init_shift, maps)["range_text"],
            "scope_hash": scope_hash(init_shift["store_id"], init_shift["post_id"],
                                     init_shift["start_min"], init_shift["end_min"]),
        })
        frozen.append({
            "employee_id": repl_id, "employee_name": repl["name"],
            "role": "counterparty", "action": "bear",
            "shift_id": orig["id"], "code": orig["code"],
            "post_name": maps["posts"][orig["post_id"]]["name"],
            "store_name": maps["stores"][orig["store_id"]]["name"],
            "start_min": orig["start_min"], "end_min": orig["end_min"],
            "range_text": shift_dict(orig, maps)["range_text"],
            "scope_hash": scope_hash(orig["store_id"], orig["post_id"], orig["start_min"], orig["end_min"]),
        })
        conn.execute(
            "INSERT INTO swap_requests(id,code,kind,store_id,requester_id,orig_shift_id,"
            "replacement_employee_id,reverse_shift_id,status,title,frozen_scope_json,"
            "lock_shift_ids_json,scope_dirty,created_clock_min,operation_id) "
            "VALUES(?,?,?,?,?,?,?,?,'consulting',?,?,?,0,?,?)",
            (req_id, code, kind, orig["store_id"], requester_id, orig_id, repl_id,
             reverse["id"] if reverse else None, title, json_dumps(frozen),
             json_dumps(lock_ids), now, op),
        )
        # 每位受影响人一条同意；发起人在提交表单时已对本人承担范围作明确确认
        init_hash = frozen[0]["scope_hash"]
        counter_hash = frozen[1]["scope_hash"]
        conn.execute(
            "INSERT INTO swap_consents(id,request_id,employee_id,party_role,status,scope_hash,"
            "created_clock_min,decided_clock_min) VALUES(?,?,?, 'initiator','consented',?,?,?)",
            (new_id("cs-"), req_id, requester_id, init_hash, now, now),
        )
        conn.execute(
            "INSERT INTO swap_consents(id,request_id,employee_id,party_role,status,scope_hash,"
            "created_clock_min) VALUES(?,?,?, 'counterparty','pending',?,?)",
            (new_id("cs-"), req_id, repl_id, counter_hash, now),
        )
        add_event(conn, type_="swap.created", operation_id=op, request_id=req_id, actor=actor,
                  message=f"{actor['name']} 发起 {code}：{title}；征询范围与锁定依赖已记录",
                  payload={"code": code, "kind": kind, "lock_ids": lock_ids,
                           "orig": orig["code"], "reverse": reverse["code"] if reverse else None})
        conn.commit()
        row = conn.execute("SELECT * FROM swap_requests WHERE id=?", (req_id,)).fetchone()
        return request_detail(conn, row, maps, now)
    except Exception:
        conn.rollback()
        raise


def _load_consulting_request(conn: sqlite3.Connection, request_id: str) -> sqlite3.Row:
    req = conn.execute("SELECT * FROM swap_requests WHERE id=?", (request_id,)).fetchone()
    if not req:
        raise error(404, "REQUEST_NOT_FOUND", "换班申请不存在")
    return req


def consent_swap(conn: sqlite3.Connection, actor: dict[str, Any], request_id: str,
                 decision: str, note: str = "") -> dict[str, Any]:
    """受影响员工同意 / 撤回本人尚未生效的同意。与批准竞争时由 IMMEDIATE 事务串行化。"""
    if decision not in ("consent", "withdraw"):
        raise error(422, "BAD_DECISION", "decision 必须是 consent 或 withdraw")
    begin_immediate(conn)
    try:
        now = get_now(conn)
        req = _load_consulting_request(conn, request_id)
        if req["status"] != "consulting":
            raise error(409, "REQUEST_NOT_CONSULTING",
                        f"申请 {req['code']} 当前状态为 {req['status']}，不能再修改同意；"
                        "已生效的换班不能倒回，如需调整请另办更换",
                        current=request_detail(conn, req))
        c = conn.execute("SELECT * FROM swap_consents WHERE request_id=? AND employee_id=?",
                         (request_id, actor["id"])).fetchone()
        if not c:
            raise error(403, "NOT_A_PARTY", "你不是该换班案的受影响人，无权对其表态")
        if decision == "consent":
            bear = _bear_shift(conn, req, actor["id"])
            new_hash = scope_hash(bear["store_id"], bear["post_id"], bear["start_min"], bear["end_min"]) if bear else c["scope_hash"]
            if c["status"] == "consented" and c["scope_hash"] == new_hash:
                conn.commit()
                return request_detail(conn, req)  # 幂等
            conn.execute(
                "UPDATE swap_consents SET status='consented', scope_hash=?, note=?, decided_clock_min=? WHERE id=?",
                (new_hash, note, now, c["id"]),
            )
            add_event(conn, type_="swap.consented", request_id=request_id, actor=actor,
                      clock_min=now,
                      message=f"{actor['name']} 明确同意 {req['code']} 中本人承担的范围",
                      payload={"scope_hash": new_hash, "previous_status": c["status"]})
        else:
            if c["status"] == "withdrawn":
                conn.commit()
                return request_detail(conn, req)  # 幂等
            if c["status"] != "consented":
                raise error(409, "NOT_CONSENTED",
                            f"当前同意状态为 {c['status']}，无需撤回；若范围已变更请按最新范围重新同意",
                            current=request_detail(conn, req))
            conn.execute(
                "UPDATE swap_consents SET status='withdrawn', note=?, decided_clock_min=? WHERE id=?",
                (note, now, c["id"]),
            )
            add_event(conn, type_="swap.withdrew", request_id=request_id, actor=actor, clock_min=now,
                      message=f"{actor['name']} 撤回了 {req['code']} 中尚未生效的同意",
                      payload={"note": note})
        conn.commit()
        return request_detail(conn, conn.execute("SELECT * FROM swap_requests WHERE id=?", (request_id,)).fetchone())
    except Exception:
        conn.rollback()
        raise


def approve_swap(conn: sqlite3.Connection, actor: dict[str, Any], request_id: str,
                 note: str = "") -> dict[str, Any]:
    """主管批准：全部同意 + 范围指纹一致 + 当前整周规则通过 + 无新争抢，然后原子换掉双方责任。"""
    begin_immediate(conn)
    try:
        now = get_now(conn)
        req = _load_consulting_request(conn, request_id)
        if req["status"] != "consulting":
            raise error(409, "REQUEST_NOT_CONSULTING",
                        f"申请 {req['code']} 已结束（{req['status']}），旧页面的批准不能生效，请刷新查看当前状态",
                        current=request_detail(conn, req))
        consents = conn.execute("SELECT * FROM swap_consents WHERE request_id=?", (request_id,)).fetchall()
        not_ready = [dict(c) for c in consents if c["status"] != "consented"]
        if not_ready:
            raise error(409, "CONSENTS_NOT_READY",
                        "尚有受影响人未给出有效同意（待同意/已撤回/范围变更后已失效），不能批准",
                        consents=[{k: c[k] for k in ("employee_id", "status")} for c in not_ready],
                        current=request_detail(conn, req))
        # 范围指纹终检：同意必须针对当前交换范围
        for c in consents:
            bear = _bear_shift(conn, req, c["employee_id"])
            if bear is None:
                continue
            expected = scope_hash(bear["store_id"], bear["post_id"], bear["start_min"], bear["end_min"])
            if c["scope_hash"] != expected:
                raise error(409, "SCOPE_CHANGED_RECONSENT",
                            f"{c['employee_id']} 的同意基于旧范围，班次已变更，必须重新征得同意后才能批准",
                            employee_id=c["employee_id"], expected_hash=expected,
                            stored_hash=c["scope_hash"], current=request_detail(conn, req))
        # 批准前再次检查同班争抢
        involved = _request_involved(req)
        for r in conn.execute("SELECT * FROM swap_requests WHERE status='consulting' AND id<>?",
                              (request_id,)).fetchall():
            if involved & _request_involved(r):
                raise error(409, "SHIFT_LOCKED", f"存在与 {req['code']} 争同一班的征询案 {r['code']}",
                             existing_code=r["code"])
        # 按当前整周重新裁决（不只是比较两行）
        candidate = _candidate_shifts_for_request(conn, req)
        maps = load_maps(conn)
        issues = rules.validate_schedule(
            candidate, all_skills(conn),
            employee_names={k: v["name"] for k, v in maps["employees"].items()},
            post_names={k: v["name"] for k, v in maps["posts"].items()})
        affected = {req["requester_id"], req["replacement_employee_id"]}
        blocking = [i for i in issues if i.get("facts", {}).get("employee_id") in affected]
        if blocking:
            raise error(422, "RULE_VIOLATIONS",
                        "按当前整周班表复核未通过（累计工时/两侧休息/岗位技能/重叠），不能批准；请调整方案或拒绝",
                        issues=blocking, projected=request_detail(conn, req)["projected"])

        # ---------- 原子生效：同时换掉双方责任，任何一步失败整体回滚 ----------
        op = new_id("op-")
        changes = {req["orig_shift_id"]: req["replacement_employee_id"]}
        if req["kind"] == "swap" and req["reverse_shift_id"]:
            changes[req["reverse_shift_id"]] = req["requester_id"]
        effect_lines = []
        for sid, new_emp in changes.items():
            sh = conn.execute("SELECT * FROM shifts WHERE id=?", (sid,)).fetchone()
            old_emp = sh["assignee_id"]
            conn.execute(
                "UPDATE shifts SET assignee_id=?, status='published', version=version+1, "
                "updated_clock_min=? WHERE id=?", (new_emp, now, sid))
            conn.execute(
                "INSERT INTO responsibilities(shift_id,store_id,post_id,assignee_id,start_min,end_min,"
                "source,source_ref,published_clock_min) VALUES(?,?,?,?,?,?, 'swap',?,?) "
                "ON CONFLICT(shift_id) DO UPDATE SET store_id=excluded.store_id,post_id=excluded.post_id,"
                "assignee_id=excluded.assignee_id,start_min=excluded.start_min,end_min=excluded.end_min,"
                "source='swap',source_ref=excluded.source_ref,published_clock_min=excluded.published_clock_min",
                (sid, sh["store_id"], sh["post_id"], new_emp, sh["start_min"], sh["end_min"],
                 req["code"], now))
            conn.execute(
                "INSERT INTO assignment_history(id,shift_id,employee_id,old_employee_id,change_type,"
                "ref_type,ref_id,operation_id,clock_min,note) VALUES(?,?,?,?, 'swap_effect',"
                "'swap_request',?,?,?,?)",
                (new_id("his-"), sid, new_emp, old_emp, req["id"], op, now,
                 f"换班 {req['code']} 生效：{old_emp} → {new_emp}"))
            # 新承担人基于本次有效办理获得本人承诺记录
            h = scope_hash(sh["store_id"], sh["post_id"], sh["start_min"], sh["end_min"])
            conn.execute(
                "INSERT INTO commitments(id,shift_id,employee_id,scope_hash,status,source,"
                "ref_request_id,confirmed_clock_min) VALUES(?,?,?,?,'confirmed','swap',?,?) "
                "ON CONFLICT(shift_id,employee_id) DO UPDATE SET scope_hash=excluded.scope_hash,"
                "status='confirmed',source='swap',ref_request_id=excluded.ref_request_id,"
                "confirmed_clock_min=excluded.confirmed_clock_min,invalidated_clock_min=NULL",
                (new_id("cmt-"), sid, new_emp, h, req["id"], now))
            effect_lines.append({"shift_id": sid, "code": sh["code"],
                                 "old_employee_id": old_emp, "new_employee_id": new_emp})
        conn.execute(
            "UPDATE swap_requests SET status='approved', decided_clock_min=?, approved_by=?, "
            "operation_id=?, scope_dirty=0 WHERE id=?",
            (now, actor["id"], op, request_id))
        add_event(conn, type_="swap.approved", operation_id=op, request_id=request_id, actor=actor,
                  clock_min=now,
                  message=f"{actor['name']} 批准 {req['code']}，双方责任已在同一事务内同时更换并生效",
                  payload={"note": note, "effects": effect_lines})
        conn.commit()
        return request_detail(conn, conn.execute("SELECT * FROM swap_requests WHERE id=?", (request_id,)).fetchone())
    except Exception:
        conn.rollback()
        raise


def reject_swap(conn: sqlite3.Connection, actor: dict[str, Any], request_id: str,
                reason: str = "") -> dict[str, Any]:
    begin_immediate(conn)
    try:
        now = get_now(conn)
        req = _load_consulting_request(conn, request_id)
        if req["status"] != "consulting":
            raise error(409, "REQUEST_NOT_CONSULTING", f"申请 {req['code']} 已结束（{req['status']}）",
                        current=request_detail(conn, req))
        conn.execute("UPDATE swap_requests SET status='rejected', decided_clock_min=?, reject_reason=? WHERE id=?",
                     (now, reason, request_id))
        add_event(conn, type_="swap.rejected", request_id=request_id, actor=actor, clock_min=now,
                  message=f"{actor['name']} 拒绝 {req['code']}：{reason or '未填写原因'}；原班责任保持不变",
                  payload={"reason": reason})
        conn.commit()
        return request_detail(conn, conn.execute("SELECT * FROM swap_requests WHERE id=?", (request_id,)).fetchone())
    except Exception:
        conn.rollback()
        raise


def cancel_swap(conn: sqlite3.Connection, actor: dict[str, Any], request_id: str,
                reason: str = "") -> dict[str, Any]:
    begin_immediate(conn)
    try:
        now = get_now(conn)
        req = _load_consulting_request(conn, request_id)
        is_requester = req["requester_id"] == actor["id"]
        if not is_requester and actor["role"] not in ("scheduler", "supervisor"):
            raise error(403, "FORBIDDEN", "只有发起人或排班/主管可以关闭征询中的申请")
        if req["status"] != "consulting":
            raise error(409, "REQUEST_NOT_CONSULTING",
                        f"申请 {req['code']} 已{req['status']}；批准后不能取消或删除来倒回实际值班，"
                        "如确需变更请另行发起一次更换",
                        current=request_detail(conn, req))
        conn.execute("UPDATE swap_requests SET status='cancelled', decided_clock_min=? WHERE id=?",
                     (now, request_id))
        add_event(conn, type_="swap.cancelled", request_id=request_id, actor=actor, clock_min=now,
                  message=f"{actor['name']} 关闭征询 {req['code']}：{reason or '发起人撤回申请'}；原班责任不变",
                  payload={"reason": reason})
        conn.commit()
        return request_detail(conn, conn.execute("SELECT * FROM swap_requests WHERE id=?", (request_id,)).fetchone())
    except Exception:
        conn.rollback()
        raise


# ---------------------------------------------------------------- 现场接班

def board_for_day(conn: sqlite3.Connection, day_index: int | None = None) -> dict[str, Any]:
    now = get_now(conn)
    if day_index is None:
        day_index = now // 1440
    day_start = day_index * 1440
    day_end = day_start + 1440
    maps = load_maps(conn)
    rows = conn.execute(
        "SELECT * FROM shifts WHERE start_min < ? AND end_min > ? "
        "ORDER BY start_min", (day_end, day_start)).fetchall()
    entries = []
    for sh in rows:
        resp = conn.execute("SELECT * FROM responsibilities WHERE shift_id=?", (sh["id"],)).fetchone()
        if not resp:
            continue  # 现场接班只面向已发布责任
        ho = conn.execute("SELECT * FROM handovers WHERE shift_id=?", (sh["id"],)).fetchone()
        entry = shift_dict(sh, maps)
        entry["expected"] = responsibility_dict(resp, maps)
        entry["handover"] = dict(ho) if ho else None
        if ho:
            incoming = maps["employees"].get(ho["incoming_employee_id"])
            entry["actual_employee"] = employee_brief(incoming)
            entry["site_status"] = ho["status"]  # checked_in | completed
            entry["late_minutes"] = max(0, int(ho["checked_in_clock_min"]) - int(sh["start_min"])) if ho["checked_in_clock_min"] is not None else None
            entry["on_duty"] = ho["status"] == "completed" and int(sh["start_min"]) <= now < int(sh["end_min"])
            entry["checked_in_text"] = fmt_full(ho["checked_in_clock_min"]) if ho["checked_in_clock_min"] else None
            entry["confirmed_text"] = fmt_full(ho["lead_confirmed_clock_min"]) if ho["lead_confirmed_clock_min"] else None
        else:
            entry["actual_employee"] = None
            entry["site_status"] = "awaiting"
            entry["late_minutes"] = None
            entry["on_duty"] = False
        entry["ongoing_now"] = int(sh["start_min"]) <= now < int(sh["end_min"])
        entries.append(entry)
    return {"day_index": day_index, "day_start_min": day_start, "day_end_min": day_end,
            "day_text": fmt(day_start), "now": clock_state(conn), "entries": entries}


def checkin(conn: sqlite3.Connection, actor: dict[str, Any], shift_id: str) -> dict[str, Any]:
    now = get_now(conn)
    sh = conn.execute("SELECT * FROM shifts WHERE id=?", (shift_id,)).fetchone()
    if not sh:
        raise error(404, "SHIFT_NOT_FOUND", "班次不存在")
    resp = conn.execute("SELECT * FROM responsibilities WHERE shift_id=?", (shift_id,)).fetchone()
    if not resp:
        raise error(409, "NOT_PUBLISHED", "该班次尚无发布责任，不能签到接班")
    expected_id = resp["assignee_id"]
    if actor["role"] == "employee" and actor["id"] != expected_id:
        raise error(403, "NOT_EXPECTED_PERSON",
                    f"该班预计接人是 {expected_id}，你不能替其签到；现场负责人可代记录")
    existing = conn.execute("SELECT * FROM handovers WHERE shift_id=?", (shift_id,)).fetchone()
    if existing and existing["status"] == "completed":
        raise error(409, "ALREADY_HANDED_OVER", "该班已完成双方交接，在岗责任已确认")
    late = max(0, now - int(sh["start_min"]))
    if existing:
        conn.execute(
            "UPDATE handovers SET incoming_employee_id=?, checked_in_clock_min=?, checked_in_by=?, "
            "status='checked_in' WHERE shift_id=?",
            (expected_id, now, actor["id"], shift_id))
    else:
        conn.execute(
            "INSERT INTO handovers(shift_id,incoming_employee_id,checked_in_clock_min,checked_in_by,status) "
            "VALUES(?,?,?,?,'checked_in')",
            (shift_id, expected_id, now, actor["id"]))
    add_event(conn, type_="site.checkin", shift_id=shift_id, actor=actor, clock_min=now,
              message=f"{actor['name']} 记录接班签到：{sh['code']} 预计接人 "
                      f"{expected_id}，{'迟到 ' + str(late) + ' 分钟' if late else '准时'}（尚待负责人确认交接）",
              payload={"late_minutes": late, "expected_employee_id": expected_id})
    return board_for_day(conn, now // 1440)


def confirm_handover(conn: sqlite3.Connection, actor: dict[str, Any], shift_id: str) -> dict[str, Any]:
    now = get_now(conn)
    sh = conn.execute("SELECT * FROM shifts WHERE id=?", (shift_id,)).fetchone()
    if not sh:
        raise error(404, "SHIFT_NOT_FOUND", "班次不存在")
    ho = conn.execute("SELECT * FROM handovers WHERE shift_id=?", (shift_id,)).fetchone()
    if not ho:
        raise error(409, "NOT_CHECKED_IN", "接班员工尚未签到，不能确认实际交接；批准换班不等于人在现场")
    if ho["status"] == "completed":
        return board_for_day(conn, now // 1440)
    conn.execute(
        "UPDATE handovers SET status='completed', lead_confirmed_clock_min=?, confirmed_by=? WHERE shift_id=?",
        (now, actor["id"], shift_id))
    add_event(conn, type_="site.handover_confirmed", shift_id=shift_id, actor=actor, clock_min=now,
              message=f"现场负责人 {actor['name']} 确认 {sh['code']} 实际交接完成，{ho['incoming_employee_id']} 成为现场在岗人",
              payload={"incoming_employee_id": ho["incoming_employee_id"]})
    return board_for_day(conn, now // 1440)


def on_duty(conn: sqlite3.Connection) -> dict[str, Any]:
    board = board_for_day(conn)
    return {"now": board["now"], "on_duty": [e for e in board["entries"] if e["on_duty"]]}


# ---------------------------------------------------------------- 追溯 / 仪表盘

def audit_list(conn: sqlite3.Connection, request_id: str | None = None,
                shift_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    sql = "SELECT * FROM audit_events WHERE 1=1"
    args: list[Any] = []
    if request_id:
        sql += " AND request_id=?"
        args.append(request_id)
    if shift_id:
        sql += " AND shift_id=?"
        args.append(shift_id)
    sql += " ORDER BY clock_min DESC, rowid DESC LIMIT ?"
    args.append(max(1, min(int(limit), 500)))
    return [audit_dict(r) for r in conn.execute(sql, args).fetchall()]


def shift_trace(conn: sqlite3.Connection, shift_id: str) -> dict[str, Any]:
    sh = conn.execute("SELECT * FROM shifts WHERE id=?", (shift_id,)).fetchone()
    if not sh:
        raise error(404, "SHIFT_NOT_FOUND", "班次不存在")
    maps = load_maps(conn)
    history = [dict(r) for r in conn.execute(
        "SELECT * FROM assignment_history WHERE shift_id=? ORDER BY clock_min,rowid", (shift_id,))]
    commitments = [dict(r) for r in conn.execute(
        "SELECT * FROM commitments WHERE shift_id=? ORDER BY confirmed_clock_min", (shift_id,))]
    ho = conn.execute("SELECT * FROM handovers WHERE shift_id=?", (shift_id,)).fetchone()
    return {
        "shift": shift_with_refs(conn, sh, maps),
        "history": history,
        "commitments": commitments,
        "handover": dict(ho) if ho else None,
        "events": audit_list(conn, shift_id=shift_id, limit=200),
    }


def dashboard(conn: sqlite3.Connection) -> dict[str, Any]:
    clock = clock_state(conn)
    week = week_payload(conn, clock["week_index"])
    reqs = list_requests(conn)
    board = board_for_day(conn)
    pending_handovers = [e for e in board["entries"] if e["site_status"] != "completed"]
    return {
        "clock": clock,
        "counts": {
            "shifts_total": conn.execute("SELECT COUNT(*) c FROM shifts").fetchone()["c"],
            "published": conn.execute("SELECT COUNT(*) c FROM shifts WHERE status='published'").fetchone()["c"],
            "drafts": conn.execute("SELECT COUNT(*) c FROM shifts WHERE status='draft'").fetchone()["c"],
            "requests_consulting": conn.execute(
                "SELECT COUNT(*) c FROM swap_requests WHERE status='consulting'").fetchone()["c"],
            "requests_approved": conn.execute(
                "SELECT COUNT(*) c FROM swap_requests WHERE status='approved'").fetchone()["c"],
            "handovers_pending": len(pending_handovers),
            "rule_issues": len(week["issues"]),
        },
        "active_requests": [r for r in reqs if r["status"] == "consulting"],
        "on_duty": [e for e in board["entries"] if e["on_duty"]],
        "pending_handovers": pending_handovers,
        "issue_counts": week["issue_counts"],
    }


# ---------------------------------------------------------------- 演示剧本

def reseed(conn: sqlite3.Connection) -> None:
    """清空并重建种子（演示重置）。"""
    conn.execute("PRAGMA foreign_keys=OFF")
    for t in ("audit_events", "sessions", "clock_state", "handovers", "assignment_history",
              "swap_consents", "swap_requests", "commitments", "responsibilities", "shifts",
              "candidate_assertions", "candidate_inquiries", "availability_windows",
              "availability_statements", "private_events",
              "skills", "posts", "stores", "employees"):
        conn.execute(f"DROP TABLE IF EXISTS {t}")
    conn.execute("PRAGMA foreign_keys=ON")
    init_schema(conn)
    seed_all(conn)
    conn.commit()


def run_showcase(conn: sqlite3.Connection) -> dict[str, Any]:
    """一键剧本：重置 -> R1(A/B 周一等长互换，跨 2 个公司日完成双方征询)
    -> R2(A/C 周五等长互换，窄范围锁不相交，已批准生效)。"""
    reseed(conn)
    a = dict(conn.execute("SELECT * FROM employees WHERE id='emp-a'").fetchone())
    b = dict(conn.execute("SELECT * FROM employees WHERE id='emp-b'").fetchone())
    c = dict(conn.execute("SELECT * FROM employees WHERE id='emp-c'").fetchone())
    zhou = dict(conn.execute("SELECT * FROM employees WHERE id='emp-zhou'").fetchone())

    set_now(conn, 600)  # 周一 10:00
    r1 = create_swap(conn, a, {
        "kind": "swap", "orig_shift_id": "sh-mon-a",
        "replacement_employee_id": "emp-b", "reverse_shift_id": "sh-mon-b",
    })
    set_now(conn, 3480)  # 周三 10:00：距发起恰好 2880 分钟 = 2 个公司日
    consent_swap(conn, b, r1["id"], "consent", "我确认承担周一 13:00-21:00 后厨班")

    set_now(conn, 3540)  # 周三 11:00
    r2 = create_swap(conn, a, {
        "kind": "swap", "orig_shift_id": "sh-fri-a",
        "replacement_employee_id": "emp-c", "reverse_shift_id": "sh-fri-c",
    })
    set_now(conn, 3545)
    consent_swap(conn, c, r2["id"], "consent")
    set_now(conn, 3600)  # 周三 12:00
    r2_done = approve_swap(conn, zhou, r2["id"], "周五两班等长、工时与休息均无冲突，批准")
    conn.commit()
    return {
        "ok": True,
        "clock": clock_state(conn),
        "r1": {"id": r1["id"], "code": r1["code"], "status": "consulting",
               "created_text": r1["created_text"]},
        "r2": {"id": r2_done["id"], "code": r2_done["code"], "status": "approved"},
        "note": "R1 双方征询跨越 2 个公司日仍在进行；R2 周五案锁范围与周一不相交，已先行批准生效。",
    }
