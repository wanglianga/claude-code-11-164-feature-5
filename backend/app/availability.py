"""新周可用时间征集 —— 断言协议（逐班征询）业务层。

协议要点（与题目约束逐条对应）：
- 员工在本人受限页面登记私人不可排事项（private_events，标题/详情仅本人可见）与
  本周“允许排班”的完整区间（availability_windows，随 availability_statements 交出）；
- 排班员看不到私人事项与声明备注，只能看到员工交出的允许区间，并只能就**具体候选班**
  逐班发起征询（candidate_inquiries），范围指纹 = 门店+岗位+起止（scope_hash）；
- 员工对每个候选班返回 accept/decline 断言（candidate_assertions）及有效期；
  未答复永远是 pending（未知），不推断为同意，也不计为拒绝；
- 重复征询同一精确范围可复用仍有效的同一断言；门店/岗位/时段任一变化即新指纹，必须重问；
- 声明撤回/更正、账号关闭、正式发布会令既有断言失效（active=0 + void_reason），
  但已发布责任不被私人日历变更删除，调整须另办换班/调整流程；
- 任何主管侧序列化器都不输出私人事件标题/详情与员工备注，审计消息同样不含私人理由。
"""
from __future__ import annotations

import sqlite3
from typing import Any

from . import rules
from .db import begin_immediate, new_id
from .deps import error
from .serializers import load_maps, scope_hash, shift_dict, json_dumps
from .timeutil import fmt, fmt_full, range_text, week_bounds

# 断言失效原因 -> 主管可见的中性说明（绝不包含员工私人理由）
VOID_REASON_TEXT = {
    "STATEMENT_WITHDRAWN": "员工已撤回本周可用声明，原断言不再可用，需重新征询",
    "STATEMENT_SUPERSEDED": "员工已更正本周可用声明，原断言按新声明复核后失效，需重新征询",
    "ACCOUNT_CLOSED": "该员工账号已关闭，历史断言归档不可复用",
    "PUBLISHED": "候选班已转正式发布，断言完成使命并归档",
    "SCOPE_CHANGED": "关联草稿班范围已变更，原断言失效",
}

INQUIRY_STATUS_TEXT = {
    "pending": "待员工答复（未知，不等于同意）",
    "accepted": "员工断言可接",
    "declined": "员工断言不可接",
    "expired": "答复窗口已过且未获答复",
    "superseded": "依据已变更，需重新征询",
    "closed": "已关闭（转问他人/标记缺员/已发布归档）",
}


# ================================================================ 基础校验

def _week_range(week_index: int) -> tuple[int, int]:
    ws, we = week_bounds(week_index)
    return ws, we


def _validate_interval(week_index: int, start: int, end: int) -> None:
    ws, we = _week_range(week_index)
    if end <= start:
        raise error(422, "BAD_INTERVAL", "结束分钟必须晚于开始分钟（跨午夜请使用次日绝对坐标）")
    if start < ws or end > we:
        raise error(422, "OUT_OF_WEEK",
                    f"区间必须完整落在第 {week_index} 个公司周内（{ws}–{we}），跨午夜仍属同一周可用，"
                    "跨公司周的区间请拆成两段")


def _merge_check(windows: list[dict[str, int]]) -> list[dict[str, int]]:
    ordered = sorted(windows, key=lambda w: (w["start_min"], w["end_min"]))
    for prev, nxt in zip(ordered, ordered[1:]):
        if nxt["start_min"] < prev["end_min"]:
            raise error(422, "WINDOWS_OVERLAP",
                        "允许区间之间不能重叠，请先合并或调整后再提交",
                        a=prev, b=nxt)
    return ordered


def _contains(windows: list[sqlite3.Row | dict[str, Any]], start: int, end: int) -> bool:
    for w in windows:
        if int(w["start_min"]) <= start and int(w["end_min"]) >= end:
            return True
    return False


def _next_inquiry_code(conn: sqlite3.Connection) -> str:
    row = conn.execute(
        "SELECT COALESCE(MAX(CAST(SUBSTR(code,4) AS INTEGER)),0) AS m FROM candidate_inquiries"
    ).fetchone()
    return f"IQ-{int(row['m']) + 1:03d}"


# ================================================================ 员工侧序列化（含私人信息，仅本人）

def _private_event_dict(ev: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(ev)
    return {
        "id": d["id"], "week_index": d["week_index"], "title": d["title"],
        "detail_text": d["detail_text"],
        "start_min": d["start_min"], "end_min": d["end_min"],
        "start_text": fmt(d["start_min"]), "end_text": fmt(d["end_min"]),
        "range_text": range_text(d["start_min"], d["end_min"]),
    }


def _window_dict(w: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(w)
    return {
        "id": d["id"], "start_min": d["start_min"], "end_min": d["end_min"],
        "start_text": fmt(d["start_min"]), "end_text": fmt(d["end_min"]),
        "range_text": range_text(d["start_min"], d["end_min"]),
        "duration_min": d["end_min"] - d["start_min"],
    }


def _statement_dict(conn: sqlite3.Connection, stmt: sqlite3.Row | None,
                    *, include_note: bool) -> dict[str, Any] | None:
    if stmt is None:
        return None
    d = dict(stmt)
    windows = [_window_dict(r) for r in conn.execute(
        "SELECT * FROM availability_windows WHERE statement_id=? ORDER BY seq,start_min", (d["id"],))]
    out = {
        "id": d["id"], "week_index": d["week_index"], "status": d["status"],
        "windows": windows,
        "submitted_clock_min": d["submitted_clock_min"],
        "submitted_text": fmt_full(d["submitted_clock_min"]),
        "withdrawn_clock_min": d["withdrawn_clock_min"],
        "withdrawn_text": fmt_full(d["withdrawn_clock_min"]) if d["withdrawn_clock_min"] is not None else None,
    }
    if include_note:
        out["note"] = d["note"]
        out["withdraw_note"] = d["withdraw_note"]
    return out


def _active_statement(conn: sqlite3.Connection, employee_id: str, week_index: int):
    return conn.execute(
        "SELECT * FROM availability_statements WHERE employee_id=? AND week_index=? AND status='active'",
        (employee_id, week_index)).fetchone()


def _latest_statement(conn: sqlite3.Connection, employee_id: str, week_index: int):
    return conn.execute(
        "SELECT * FROM availability_statements WHERE employee_id=? AND week_index=? "
        "ORDER BY submitted_clock_min DESC, rowid DESC LIMIT 1",
        (employee_id, week_index)).fetchone()


# ================================================================ 断言/征询通用序列化

def _assertion_dict(conn: sqlite3.Connection, a: sqlite3.Row | dict[str, Any],
                    maps: dict[str, Any], *, viewer_is_employee: bool) -> dict[str, Any]:
    d = dict(a)
    out = {
        "id": d["id"], "inquiry_id": d["inquiry_id"], "decision": d["decision"],
        "decision_text": "可接" if d["decision"] == "accept" else "不可接",
        "store_id": d["store_id"], "post_id": d["post_id"],
        "store_name": maps["stores"].get(d["store_id"], {}).get("name", d["store_id"]),
        "post_name": maps["posts"].get(d["post_id"], {}).get("name", d["post_id"]),
        "start_min": d["start_min"], "end_min": d["end_min"],
        "range_text": range_text(d["start_min"], d["end_min"]),
        "scope_hash": d["scope_hash"],
        "valid_from_min": d["valid_from_min"], "valid_to_min": d["valid_to_min"],
        "valid_from_text": fmt_full(d["valid_from_min"]),
        "valid_to_text": fmt_full(d["valid_to_min"]),
        "active": bool(d["active"]),
        "voided_clock_min": d["voided_clock_min"],
        "voided_text": fmt_full(d["voided_clock_min"]) if d["voided_clock_min"] is not None else None,
        "void_reason": d["void_reason"],
        "void_reason_text": VOID_REASON_TEXT.get(d["void_reason"], d["void_reason"] or ""),
        "created_clock_min": d["created_clock_min"],
        "created_text": fmt_full(d["created_clock_min"]),
        "basis_statement_id": d["basis_statement_id"],
    }
    if viewer_is_employee:
        out["note"] = d["note"] if "note" in d.keys() else ""
    return out


def sweep_expired(conn: sqlite3.Connection, now: int | None = None) -> int:
    """把答复时限已过仍 pending 的征询单置为 expired（过期不等于拒绝，长期不答复保持“未知”语义）。"""
    now = services_now(conn) if now is None else now
    cur = conn.execute(
        "UPDATE candidate_inquiries SET status='expired', close_reason='REPLY_TIMEOUT' "
        "WHERE status='pending' AND reply_deadline_min < ?", (now,))
    return cur.rowcount


def _inquiry_dict(conn: sqlite3.Connection, inq: sqlite3.Row | dict[str, Any],
                  maps: dict[str, Any], now: int | None = None, *, viewer_id: str | None = None) -> dict[str, Any]:
    d = dict(inq)
    now = services_now(conn) if now is None else now
    emp = maps["employees"].get(d["employee_id"])
    post = maps["posts"].get(d["post_id"])
    store = maps["stores"].get(d["store_id"])
    assertion = conn.execute(
        "SELECT * FROM candidate_assertions WHERE id=?", (d["assertion_id"],)).fetchone() \
        if d["assertion_id"] else None
    viewer_is_employee = viewer_id == d["employee_id"]
    overdue = d["status"] == "pending" and now > int(d["reply_deadline_min"])
    linked_shift = None
    if d["linked_draft_shift_id"]:
        row = conn.execute("SELECT * FROM shifts WHERE id=?", (d["linked_draft_shift_id"],)).fetchone()
        if row:
            linked_shift = shift_dict(row, maps)
    out = {
        "id": d["id"], "code": d["code"], "employee_id": d["employee_id"],
        "employee_name": emp["name"] if emp else d["employee_id"],
        "employee_no": emp["employee_no"] if emp else None,
        "employee_active": bool(emp["active"]) if emp else False,
        "week_index": d["week_index"],
        "store_id": d["store_id"], "store_name": store["name"] if store else d["store_id"],
        "post_id": d["post_id"], "post_name": post["name"] if post else d["post_id"],
        "start_min": d["start_min"], "end_min": d["end_min"],
        "start_text": fmt(d["start_min"]), "end_text": fmt(d["end_min"]),
        "range_text": range_text(d["start_min"], d["end_min"]),
        "scope_hash": d["scope_hash"],
        "status": d["status"], "status_text": INQUIRY_STATUS_TEXT.get(d["status"], d["status"]),
        "reply_deadline_min": d["reply_deadline_min"],
        "reply_deadline_text": fmt_full(d["reply_deadline_min"]),
        "overdue": overdue,
        "created_clock_min": d["created_clock_min"],
        "created_text": fmt_full(d["created_clock_min"]),
        "decided_clock_min": d["decided_clock_min"],
        "decided_text": fmt_full(d["decided_clock_min"]) if d["decided_clock_min"] is not None else None,
        "waiting_minutes": max(0, now - int(d["created_clock_min"])) if d["status"] == "pending" else None,
        "remaining_minutes": max(0, int(d["reply_deadline_min"]) - now) if d["status"] == "pending" else None,
        "close_reason": d["close_reason"],
        "linked_draft_shift_id": d["linked_draft_shift_id"],
        "linked_shift": linked_shift,
        "reused_from_assertion_id": d["reused_from_assertion_id"] if "reused_from_assertion_id" in d.keys() else None,
        "reused": bool(d["reused_from_assertion_id"]) if "reused_from_assertion_id" in d.keys() else False,
        "assertion": _assertion_dict(conn, assertion, maps, viewer_is_employee=True) if assertion
                      and viewer_is_employee else
                      (_assertion_dict(conn, assertion, maps, viewer_is_employee=False) if assertion else None),
    }
    return out


def services_now(conn: sqlite3.Connection) -> int:
    from .services import get_now
    return get_now(conn)


# ================================================================ 员工本人页面

def my_availability_page(conn: sqlite3.Connection, emp: dict[str, Any], week_index: int) -> dict[str, Any]:
    from .services import clock_state
    ws, we = _week_range(week_index)
    sweep_expired(conn)
    events = [_private_event_dict(r) for r in conn.execute(
        "SELECT * FROM private_events WHERE employee_id=? AND week_index=? ORDER BY start_min",
        (emp["id"], week_index))]
    stmt = _latest_statement(conn, emp["id"], week_index)
    statement = _statement_dict(conn, stmt, include_note=True)
    inquiries = [_inquiry_dict(conn, r, load_maps(conn), viewer_id=emp["id"]) for r in conn.execute(
        "SELECT * FROM candidate_inquiries WHERE employee_id=? AND week_index=? "
        "ORDER BY created_clock_min, rowid", (emp["id"], week_index))]
    assertions = [_assertion_dict(conn, r, load_maps(conn), viewer_is_employee=True) for r in conn.execute(
        "SELECT * FROM candidate_assertions WHERE employee_id=? AND start_min>=? AND end_min<=? "
        "ORDER BY created_clock_min DESC", (emp["id"], ws, we))]
    my_shifts = [dict(r) for r in conn.execute(
        "SELECT * FROM shifts WHERE assignee_id=? AND start_min < ? AND end_min > ? ORDER BY start_min",
        (emp["id"], we, ws))]
    # 个人页面据私人安排给候选班提示冲突（仅本人可见，标题在本人页面合法展示）
    for iq in inquiries:
        hints = _conflict_hints(iq, events, my_shifts)
        iq["conflict_hints"] = hints
    return {
        "week_index": week_index, "week_start_min": ws, "week_end_min": we,
        "clock": clock_state(conn),
        "private_events": events,
        "statement": statement,
        "inquiries": inquiries,
        "assertions": assertions,
        "privacy": {
            "staff_visible_scope": "仅员工交出的允许区间与逐班断言；私人事项标题/详情、声明备注从不返回主管",
            "private_events_returned_to_staff": False,
        },
    }


def _conflict_hints(iq: dict[str, Any], events: list[dict[str, Any]],
                    my_shifts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    hints: list[dict[str, Any]] = []
    s, e = iq["start_min"], iq["end_min"]
    for ev in events:
        if max(s, ev["start_min"]) < min(e, ev["end_min"]):
            hints.append({"kind": "private_event", "level": "block",
                          "message": f"与你的私人事项「{ev['title']}」时间重叠（{ev['range_text']}）"})
    for sh in my_shifts:
        if sh["id"] == iq.get("linked_draft_shift_id"):
            continue
        if max(s, sh["start_min"]) < min(e, sh["end_min"]):
            hints.append({"kind": "shift_overlap", "level": "block",
                          "message": f"与你名下班次 {sh['code']}（{range_text(sh['start_min'], sh['end_min'])}）重叠"})
        elif (int(sh["end_min"]) <= s and s - int(sh["end_min"]) < 600) or \
                (int(sh["start_min"]) >= e and int(sh["start_min"]) - e < 600):
            hints.append({"kind": "rest", "level": "warn",
                          "message": f"与相邻班次 {sh['code']} 间隔不足 10 小时休息"})
    return hints


# ---- 私人事项 CRUD（本人）

def create_private_event(conn: sqlite3.Connection, emp: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    _validate_interval(body["week_index"], int(body["start_min"]), int(body["end_min"]))
    now = services_now(conn)
    eid = new_id("pe-")
    conn.execute(
        "INSERT INTO private_events(id,employee_id,week_index,title,detail_text,start_min,end_min,"
        "created_clock_min,updated_clock_min) VALUES(?,?,?,?,?,?,?,?,?)",
        (eid, emp["id"], body["week_index"], body["title"].strip(), body.get("detail_text", ""),
         int(body["start_min"]), int(body["end_min"]), now, now))
    from .services import add_event
    add_event(conn, type_="availability.private_event_created", actor=emp,
              message=f"{emp['name']} 在本人页面登记第 {body['week_index']} 周一条私人不可排事项（内容仅本人可见）",
              payload={"week_index": body["week_index"],
                       "range": [int(body["start_min"]), int(body["end_min"])]})
    return my_availability_page(conn, emp, body["week_index"])


def update_private_event(conn: sqlite3.Connection, emp: dict[str, Any], event_id: str,
                         body: dict[str, Any]) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM private_events WHERE id=?", (event_id,)).fetchone()
    if not row:
        raise error(404, "PRIVATE_EVENT_NOT_FOUND", "私人事项不存在")
    if row["employee_id"] != emp["id"]:
        raise error(403, "FORBIDDEN", "只能修改本人的私人事项")
    fields = {k: v for k, v in body.items() if v is not None}
    start = int(fields.get("start_min", row["start_min"]))
    end = int(fields.get("end_min", row["end_min"]))
    week_index = row["week_index"]
    _validate_interval(week_index, start, end)
    if not fields:
        raise error(422, "NO_CHANGE", "没有可更新字段")
    sets = ", ".join(f"{k}=?" for k in fields)
    conn.execute(f"UPDATE private_events SET {sets}, updated_clock_min=? WHERE id=?",
                 (*fields.values(), services_now(conn), event_id))
    return my_availability_page(conn, emp, week_index)


def delete_private_event(conn: sqlite3.Connection, emp: dict[str, Any], event_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM private_events WHERE id=?", (event_id,)).fetchone()
    if not row:
        raise error(404, "PRIVATE_EVENT_NOT_FOUND", "私人事项不存在")
    if row["employee_id"] != emp["id"]:
        raise error(403, "FORBIDDEN", "只能删除本人的私人事项")
    week_index = row["week_index"]
    conn.execute("DELETE FROM private_events WHERE id=?", (event_id,))
    return my_availability_page(conn, emp, week_index)


# ---- 可用声明：提交/更正/撤回

def _void_assertions(conn: sqlite3.Connection, employee_id: str, reason: str, now: int,
                     *, statement_id: str | None = None) -> int:
    sql = ("UPDATE candidate_assertions SET active=0, voided_clock_min=?, void_reason=? "
           "WHERE employee_id=? AND active=1")
    args: list[Any] = [now, reason, employee_id]
    if statement_id is not None:
        sql += " AND basis_statement_id=?"
        args.append(statement_id)
    cur = conn.execute(sql, args)
    return cur.rowcount


def _supersede_voided_inquiries(conn: sqlite3.Connection, employee_id: str,
                                week_index: int | None) -> int:
    """断言已失效、且尚未落成草稿班的征询单转为“需重询”；
    已关联草稿班的单子保留（责任走承诺/发布链，不受私人日历变更影响）。"""
    sql = (
        "UPDATE candidate_inquiries SET status='superseded', close_reason='ASSERTION_VOIDED' "
        "WHERE employee_id=? AND status IN ('accepted','declined') "
        "AND linked_draft_shift_id IS NULL "
        "AND assertion_id IN (SELECT id FROM candidate_assertions WHERE active=0)")
    args: list[Any] = [employee_id]
    if week_index is not None:
        sql += " AND week_index=?"
        args.append(week_index)
    return conn.execute(sql, args).rowcount


def submit_statement(conn: sqlite3.Connection, emp: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    """提交新（或更正）本周可用声明。立即事务：旧声明撤回、旧断言按依据失效、征询单按覆盖关系重估。"""
    week_index = body["week_index"]
    begin_immediate(conn)
    try:
        now = services_now(conn)
        raw_windows = body.get("windows") or []
        if not raw_windows:
            raise error(422, "NO_WINDOWS", "至少交出一个允许排班区间；若本周完全不可排，请使用“撤回/暂不开放”")
        norm = [{"start_min": int(w["start_min"]), "end_min": int(w["end_min"])} for w in raw_windows]
        for w in norm:
            _validate_interval(week_index, w["start_min"], w["end_min"])
        norm = _merge_check(norm)

        prior = _active_statement(conn, emp["id"], week_index)
        prior_id = prior["id"] if prior else None
        if prior:
            conn.execute(
                "UPDATE availability_statements SET status='withdrawn', withdrawn_clock_min=? "
                "WHERE id=?", (now, prior_id))
            voided = _void_assertions(conn, emp["id"], "STATEMENT_SUPERSEDED", now, statement_id=prior_id)
            _supersede_voided_inquiries(conn, emp["id"], week_index)
        else:
            voided = 0

        sid = new_id("st-")
        conn.execute(
            "INSERT INTO availability_statements(id,employee_id,week_index,status,note,"
            "submitted_clock_min) VALUES(?,?,?, 'active',?,?)",
            (sid, emp["id"], week_index, body.get("note", ""), now))
        for seq, w in enumerate(norm):
            conn.execute(
                "INSERT INTO availability_windows(id,statement_id,employee_id,week_index,"
                "start_min,end_min,seq) VALUES(?,?,?,?,?,?,?)",
                (new_id("aw-"), sid, emp["id"], week_index, w["start_min"], w["end_min"], seq))

        # 仍在等待答复的征询单：新窗口仍覆盖则保留，否则标记 superseded（需重询，不给私人理由）
        superseded_inquiries = 0
        new_windows = list(conn.execute(
            "SELECT * FROM availability_windows WHERE statement_id=?", (sid,)))
        for iq in conn.execute(
                "SELECT * FROM candidate_inquiries WHERE employee_id=? AND week_index=? AND status='pending'",
                (emp["id"], week_index)).fetchall():
            if not _contains(new_windows, iq["start_min"], iq["end_min"]):
                conn.execute("UPDATE candidate_inquiries SET status='superseded', close_reason='STATEMENT_CHANGED' WHERE id=?",
                             (iq["id"],))
                superseded_inquiries += 1

        from .services import add_event
        add_event(conn, type_="availability.statement_submitted", actor=emp, clock_min=now,
                  message=("更" if prior else "初") +
                          f"次提交第 {week_index} 周可用声明：交出 {len(norm)} 个允许排班区间",
                  payload={"week_index": week_index, "window_count": len(norm),
                           "windows": [[w["start_min"], w["end_min"]] for w in norm],
                           "superseded_inquiries": superseded_inquiries, "voided_assertions": voided,
                           "corrected": bool(prior)})
        conn.commit()
        return my_availability_page(conn, emp, week_index)
    except Exception:
        conn.rollback()
        raise


def withdraw_statement(conn: sqlite3.Connection, emp: dict[str, Any], week_index: int,
                       note: str) -> dict[str, Any]:
    begin_immediate(conn)
    try:
        now = services_now(conn)
        stmt = _active_statement(conn, emp["id"], week_index)
        if not stmt:
            raise error(409, "NO_ACTIVE_STATEMENT", "本周没有处于有效状态的可用声明，无需撤回")
        conn.execute(
            "UPDATE availability_statements SET status='withdrawn', withdrawn_clock_min=?, withdraw_note=? WHERE id=?",
            (now, note, stmt["id"]))
        voided = _void_assertions(conn, emp["id"], "STATEMENT_WITHDRAWN", now, statement_id=stmt["id"])
        _supersede_voided_inquiries(conn, emp["id"], week_index)
        cur = conn.execute(
            "UPDATE candidate_inquiries SET status='superseded', close_reason='STATEMENT_WITHDRAWN' "
            "WHERE employee_id=? AND week_index=? AND status='pending'",
            (emp["id"], week_index))
        from .services import add_event
        add_event(conn, type_="availability.statement_withdrawn", actor=emp, clock_min=now,
                  message=f"{emp['name']} 撤回第 {week_index} 周可用声明；未生效断言全部失效，待答复征询需重询",
                  payload={"week_index": week_index, "voided_assertions": voided,
                           "superseded_inquiries": cur.rowcount})
        conn.commit()
        return my_availability_page(conn, emp, week_index)
    except Exception:
        conn.rollback()
        raise


# ================================================================ 员工答复征询

def reply_inquiry(conn: sqlite3.Connection, emp: dict[str, Any], inquiry_id: str,
                  decision: str, note: str) -> dict[str, Any]:
    begin_immediate(conn)
    try:
        now = services_now(conn)
        inq = conn.execute("SELECT * FROM candidate_inquiries WHERE id=?", (inquiry_id,)).fetchone()
        if not inq:
            raise error(404, "INQUIRY_NOT_FOUND", "候选征询单不存在")
        if inq["employee_id"] != emp["id"]:
            raise error(403, "NOT_YOUR_INQUIRY", "只能答复发给本人的候选征询")
        if inq["status"] != "pending":
            raise error(409, "INQUIRY_NOT_PENDING",
                        f"征询单 {inq['code']} 当前状态为 {inq['status']}，不能再答复；"
                        "若主管仍需该班，请由主管重新发起征询",
                        current=_inquiry_dict(conn, inq, load_maps(conn), now, viewer_id=emp["id"]))
        if now > int(inq["reply_deadline_min"]):
            raise error(409, "REPLY_WINDOW_CLOSED",
                        "答复时限已过，该候选保持“未知”，请联系排班员重新发起征询")
        stmt = _active_statement(conn, emp["id"], inq["week_index"])
        if not stmt:
            raise error(409, "NO_ACTIVE_STATEMENT",
                        "你尚未提交本周可用声明，请先在本人页面登记允许排班区间后再答复")
        windows = list(conn.execute(
            "SELECT * FROM availability_windows WHERE statement_id=?", (stmt["id"],)))
        if decision == "accept" and not _contains(windows, inq["start_min"], inq["end_min"]):
            raise error(409, "OUTSIDE_WINDOWS",
                        "该候选班不在你当前交出的允许区间内，不能答“可接”；"
                        "如确需调整，请先更正本周可用声明再答复")
        ws, we = _week_range(inq["week_index"])
        aid = new_id("ca-")
        conn.execute(
            "INSERT INTO candidate_assertions(id,inquiry_id,employee_id,decision,note,store_id,post_id,"
            "start_min,end_min,scope_hash,basis_statement_id,valid_from_min,valid_to_min,active,"
            "created_clock_min) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,1,?)",
            (aid, inquiry_id, emp["id"], decision, note, inq["store_id"], inq["post_id"],
             inq["start_min"], inq["end_min"], inq["scope_hash"], stmt["id"], now, we, now))
        new_status = "accepted" if decision == "accept" else "declined"
        conn.execute(
            "UPDATE candidate_inquiries SET status=?, decided_clock_min=?, assertion_id=? WHERE id=?",
            (new_status, now, aid, inquiry_id))
        from .services import add_event
        add_event(conn, type_=f"availability.inquiry_{decision}ed", actor=emp, clock_min=now,
                  request_id=inquiry_id,
                  message=f"{emp['name']} 对候选征询 {inq['code']} 作出断言："
                          + ("可接" if decision == "accept" else "不可接")
                          + f"（{range_text(inq['start_min'], inq['end_min'])}），有效期至本公司周末",
                  payload={"inquiry_code": inq["code"], "decision": decision,
                           "scope_hash": inq["scope_hash"]})
        conn.commit()
        return my_availability_page(conn, emp, inq["week_index"])
    except Exception:
        conn.rollback()
        raise


# ================================================================ 排班员侧：征集看板

def staff_board(conn: sqlite3.Connection, week_index: int) -> dict[str, Any]:
    from .services import clock_state
    maps = load_maps(conn)
    ws, we = _week_range(week_index)
    now = services_now(conn)
    sweep_expired(conn, now)
    employees_out = []
    for emp_row in conn.execute("SELECT * FROM employees WHERE role='employee' ORDER BY employee_no").fetchall():
        eid = emp_row["id"]
        stmt = _active_statement(conn, eid, week_index)
        inquiries = conn.execute(
            "SELECT * FROM candidate_inquiries WHERE employee_id=? AND week_index=? ORDER BY created_clock_min,rowid",
            (eid, week_index)).fetchall()
        iq_stats = {"pending": 0, "accepted": 0, "declined": 0, "superseded": 0,
                    "closed": 0, "overdue": 0, "expired": 0}
        for r in inquiries:
            iq_stats[r["status"]] = iq_stats.get(r["status"], 0) + 1
            if r["status"] == "pending" and now > int(r["reply_deadline_min"]):
                iq_stats["overdue"] += 1
        # 断言协议下主管实际取得的范围：仅限仍有效断言覆盖的精确候选班，
        # 员工声明里那些“从未被问过”的允许区间不会出现在这里。
        obtained_ranges = []
        for a in conn.execute(
                "SELECT * FROM candidate_assertions WHERE employee_id=? AND active=1 "
                "AND start_min>=? AND end_min<=? ORDER BY created_clock_min",
                (eid, ws, we)).fetchall():
            obtained_ranges.append({
                "decision": a["decision"],
                "store_name": maps["stores"].get(a["store_id"], {}).get("name", a["store_id"]),
                "post_name": maps["posts"].get(a["post_id"], {}).get("name", a["post_id"]),
                "start_min": a["start_min"], "end_min": a["end_min"],
                "range_text": range_text(a["start_min"], a["end_min"]),
                "valid_to_text": fmt_full(a["valid_to_min"]),
                "scope_hash": a["scope_hash"],
            })
        employees_out.append({
            "id": eid, "employee_no": emp_row["employee_no"], "name": emp_row["name"],
            "active": bool(emp_row["active"]),
            "statement_status": stmt["status"] if stmt else "none",
            "statement_submitted_text": fmt_full(stmt["submitted_clock_min"]) if stmt else None,
            "window_count": len(conn.execute(
                "SELECT 1 FROM availability_windows WHERE statement_id=?",
                (stmt["id"],)).fetchall()) if stmt else 0,
            # 注意：不含 availability_windows 的具体区间——未问过的空档不离开员工本人页面
            "obtained_ranges": obtained_ranges,
            "inquiry_stats": iq_stats,
            "inquiries": [_inquiry_dict(conn, r, maps, now) for r in inquiries],
        })
    return {
        "week_index": week_index, "week_start_min": ws, "week_end_min": we,
        "clock": clock_state(conn),
        "stores": [dict(r) for r in conn.execute("SELECT * FROM stores ORDER BY code")],
        "posts": [dict(r) for r in conn.execute("SELECT * FROM posts ORDER BY store_id,code")],
        "employees": employees_out,
        "privacy": {
            "private_events_returned": False,
            "full_windows_returned": False,
            "statement_notes_returned": False,
            "assertion_employee_notes_returned": False,
            "notice": "本接口只输出员工对具体候选班作出的有效断言范围；完整允许区间、私人事项原因与具体事件、"
                      "声明备注均不离开员工本人页面，未征询过的空档主管不可见",
        },
    }


def list_inquiries(conn: sqlite3.Connection, week_index: int | None = None,
                   viewer: dict[str, Any] | None = None) -> dict[str, Any]:
    maps = load_maps(conn)
    now = services_now(conn)
    sql = "SELECT * FROM candidate_inquiries WHERE 1=1"
    args: list[Any] = []
    if week_index is not None:
        sql += " AND week_index=?"
        args.append(week_index)
    # 员工只能看到发给本人的征询单，不能借列表接口观察他人的可接/不可接空档
    if viewer is not None and viewer.get("role") == "employee":
        sql += " AND employee_id=?"
        args.append(viewer["id"])
    sql += " ORDER BY created_clock_min DESC, rowid DESC"
    rows = conn.execute(sql, args).fetchall()
    return {"inquiries": [_inquiry_dict(conn, r, maps, now, viewer_id=viewer["id"] if viewer else None)
                          for r in rows], "clock": now}


def inquiry_detail(conn: sqlite3.Connection, inquiry_id: str,
                   viewer: dict[str, Any] | None = None) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM candidate_inquiries WHERE id=?", (inquiry_id,)).fetchone()
    if not row:
        raise error(404, "INQUIRY_NOT_FOUND", "候选征询单不存在")
    if viewer is not None and viewer.get("role") == "employee" and row["employee_id"] != viewer["id"]:
        # 不暴露他人征询的存在与否，统一按“不存在”处理，避免可枚举的侧信道
        raise error(404, "INQUIRY_NOT_FOUND", "候选征询单不存在")
    return _inquiry_dict(conn, row, load_maps(conn), viewer_id=viewer["id"] if viewer else None)


# ---- 发起征询（含规则预检、断言复用、账号关闭拦截）

def _rule_precheck(conn: sqlite3.Connection, employee_id: str, store_id: str, post_id: str,
                   start: int, end: int, linked_shift_id: str | None) -> list[dict[str, Any]]:
    """与换班同口径：已发布责任 + 虚拟候选班（及关联草稿）做整周规则预检。"""
    candidate: list[dict[str, Any]] = []
    for r in conn.execute("SELECT * FROM shifts WHERE status='published'").fetchall():
        candidate.append(dict(r))
    if linked_shift_id:
        row = conn.execute("SELECT * FROM shifts WHERE id=?", (linked_shift_id,)).fetchone()
        # 关联草稿若与虚拟候选同范围，虚拟班即其投影，避免把同一班算两次导致自重叠
        if row and not (row["assignee_id"] == employee_id and row["store_id"] == store_id
                        and row["post_id"] == post_id
                        and row["start_min"] == start and row["end_min"] == end):
            candidate.append(dict(row))
    candidate.append({
        "id": "candidate-virtual", "code": "CANDIDATE",
        "store_id": store_id, "post_id": post_id, "assignee_id": employee_id,
        "start_min": start, "end_min": end, "status": "draft",
    })
    maps = load_maps(conn)
    issues = rules.validate_schedule(
        candidate,
        [dict(r) for r in conn.execute("SELECT * FROM skills")],
        employee_names={k: v["name"] for k, v in maps["employees"].items()},
        post_names={k: v["name"] for k, v in maps["posts"].items()})
    return [i for i in issues if i.get("facts", {}).get("employee_id") == employee_id]


def create_inquiry(conn: sqlite3.Connection, actor: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    begin_immediate(conn)
    try:
        now = services_now(conn)
        week_index = int(body["week_index"])
        start, end = int(body["start_min"]), int(body["end_min"])
        _validate_interval(week_index, start, end)
        emp = conn.execute("SELECT * FROM employees WHERE id=?", (body["employee_id"],)).fetchone()
        if not emp:
            raise error(404, "EMPLOYEE_NOT_FOUND", "员工不存在")
        if not emp["active"]:
            raise error(409, "EMPLOYEE_INACTIVE",
                        "该员工账号已关闭，不能发起新征询，历史断言也不可复用（重放防护）")
        post = conn.execute("SELECT * FROM posts WHERE id=?", (body["post_id"],)).fetchone()
        if not post:
            raise error(404, "POST_NOT_FOUND", "岗位不存在")
        store = conn.execute("SELECT * FROM stores WHERE id=?", (body["store_id"],)).fetchone()
        if not store:
            raise error(404, "STORE_NOT_FOUND", "门店不存在")
        if post["store_id"] != store["id"]:
            raise error(422, "POST_STORE_MISMATCH", "该岗位不属于所选门店")
        linked = body.get("linked_draft_shift_id")
        if linked and not conn.execute("SELECT 1 FROM shifts WHERE id=?", (linked,)).fetchone():
            raise error(404, "LINKED_SHIFT_NOT_FOUND", "关联草稿班不存在")
        h = scope_hash(store["id"], post["id"], start, end)

        # 同范围已有待答复征询 -> 不重复轰炸
        dup = conn.execute(
            "SELECT * FROM candidate_inquiries WHERE employee_id=? AND scope_hash=? AND status='pending' "
            "ORDER BY created_clock_min DESC LIMIT 1", (emp["id"], h)).fetchone()
        if dup:
            raise error(409, "INQUIRY_PENDING",
                        f"同一员工同一精确范围的征询 {dup['code']} 仍在等待答复，请勿重复发起；"
                        "未答复保持未知，不会被当作同意或拒绝",
                        current=_inquiry_dict(conn, dup, load_maps(conn), now))

        # 规则预检（技能有效期/休息/工时/重叠）——与换班同样的硬门禁
        issues = _rule_precheck(conn, emp["id"], store["id"], post["id"], start, end, linked)
        if issues:
            raise error(422, "PREFLIGHT_RULE_VIOLATIONS",
                        "候选班在当前整周规则下不满足（技能覆盖/10h休息/40h工时/重叠），不能发起征询",
                        issues=issues)

        deadline = now + max(1, int(body.get("reply_window_min", 30)))
        reused = None
        # 复用：同精确范围 + 仍有效断言 + 声明仍 active + 账号正常
        prior = conn.execute(
            "SELECT * FROM candidate_inquiries WHERE employee_id=? AND scope_hash=? AND status IN "
            "('accepted','declined') ORDER BY decided_clock_min DESC LIMIT 1", (emp["id"], h)).fetchone()
        if prior and prior["assertion_id"]:
            a = conn.execute("SELECT * FROM candidate_assertions WHERE id=?",
                             (prior["assertion_id"],)).fetchone()
            stmt_ok = _active_statement(conn, emp["id"], week_index) is not None
            if (a and a["active"] and emp["active"] and stmt_ok
                    and now <= int(a["valid_to_min"])):
                reused = a

        iid = new_id("iq-")
        code = _next_inquiry_code(conn)
        try:
            conn.execute(
                "INSERT INTO candidate_inquiries(id,code,employee_id,week_index,store_id,post_id,start_min,"
                "end_min,scope_hash,reply_deadline_min,status,created_clock_min,assertion_id,"
                "linked_draft_shift_id,reused_from_assertion_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (iid, code, emp["id"], week_index, store["id"], post["id"], start, end, h,
                 deadline, "pending" if not reused else ("accepted" if reused["decision"] == "accept" else "declined"),
                 now, reused["id"] if reused else None, linked, reused["id"] if reused else None))
        except sqlite3.IntegrityError as exc:
            raise error(409, "INQUIRY_PENDING",
                        "同一员工同一精确范围已有征询单在等待答复，请勿重复发起；未答复保持未知，不会被当作同意或拒绝"
                        ) from exc
        from .services import add_event
        if reused:
            add_event(conn, type_="availability.inquiry_reused", actor=actor, clock_min=now,
                      request_id=iid,
                      message=f"重复征询同精确范围，{emp['name']} 仍有效的断言被复用：{code} 直接得到"
                              + ("“可接”" if reused["decision"] == "accept" else "“不可接”"),
                      payload={"inquiry_code": code, "reused_assertion": reused["id"],
                               "scope_hash": h, "same_scope": True})
        else:
            add_event(conn, type_="availability.inquiry_created", actor=actor, clock_min=now,
                      request_id=iid,
                      message=f"向 {emp['name']} 发起逐班征询 {code}：{store['name']} · "
                              f"{post['name']} · {range_text(start, end)}，答复时限 {body.get('reply_window_min', 30)} 分钟",
                      payload={"inquiry_code": code, "scope_hash": h,
                               "reply_window_min": body.get("reply_window_min", 30)})
        conn.commit()
        row = conn.execute("SELECT * FROM candidate_inquiries WHERE id=?", (iid,)).fetchone()
        return _inquiry_dict(conn, row, load_maps(conn), now)
    except Exception:
        conn.rollback()
        raise


def close_inquiry(conn: sqlite3.Connection, actor: dict[str, Any], inquiry_id: str,
                  reason: str) -> dict[str, Any]:
    begin_immediate(conn)
    try:
        inq = conn.execute("SELECT * FROM candidate_inquiries WHERE id=?", (inquiry_id,)).fetchone()
        if not inq:
            raise error(404, "INQUIRY_NOT_FOUND", "候选征询单不存在")
        if inq["status"] in ("accepted", "declined", "closed"):
            raise error(409, "INQUIRY_NOT_OPEN",
                        f"征询单 {inq['code']} 已处于 {inq['status']}，不能再关闭",
                        current=_inquiry_dict(conn, inq, load_maps(conn)))
        now = services_now(conn)
        conn.execute("UPDATE candidate_inquiries SET status='closed', close_reason=? WHERE id=?",
                     (reason or "MANUAL_CLOSE", inquiry_id))
        from .services import add_event
        add_event(conn, type_="availability.inquiry_closed", actor=actor, clock_min=now,
                  request_id=inquiry_id,
                  message=f"征询 {inq['code']} 被排班侧关闭：{reason or '转问他人/标记缺员'}；"
                          "未答复不计为员工拒绝",
                  payload={"inquiry_code": inq["code"], "reason": reason or "MANUAL_CLOSE"})
        conn.commit()
        return _inquiry_dict(conn, conn.execute(
            "SELECT * FROM candidate_inquiries WHERE id=?", (inquiry_id,)).fetchone(), load_maps(conn))
    except Exception:
        conn.rollback()
        raise


def link_draft_shift(conn: sqlite3.Connection, actor: dict[str, Any], inquiry_id: str,
                     shift_id: str) -> dict[str, Any]:
    inq = conn.execute("SELECT * FROM candidate_inquiries WHERE id=?", (inquiry_id,)).fetchone()
    if not inq:
        raise error(404, "INQUIRY_NOT_FOUND", "候选征询单不存在")
    sh = conn.execute("SELECT * FROM shifts WHERE id=?", (shift_id,)).fetchone()
    if not sh:
        raise error(404, "SHIFT_NOT_FOUND", "班次不存在")
    if scope_hash(sh["store_id"], sh["post_id"], sh["start_min"], sh["end_min"]) != inq["scope_hash"] \
            or sh["assignee_id"] != inq["employee_id"]:
        raise error(422, "SCOPE_MISMATCH",
                    "只有同员工、同门店岗位、同起止范围的草稿班才能关联到该征询单")
    conn.execute("UPDATE candidate_inquiries SET linked_draft_shift_id=? WHERE id=?", (shift_id, inq["id"]))
    from .services import add_event
    add_event(conn, type_="availability.draft_linked", actor=actor,
              request_id=inquiry_id, shift_id=shift_id,
              message=f"征询 {inq['code']} 关联草稿班 {sh['code']}：断言“可接”仅表示可考虑，仍待本人承诺与正式发布",
              payload={"inquiry_code": inq["code"], "shift_id": shift_id})
    return _inquiry_dict(conn, conn.execute(
        "SELECT * FROM candidate_inquiries WHERE id=?", (inquiry_id,)).fetchone(), load_maps(conn))


def inquiry_to_draft_shift(conn: sqlite3.Connection, actor: dict[str, Any],
                           inquiry_id: str) -> dict[str, Any]:
    """员工断言“可接”后，排班员把候选范围落成草稿班（断言只是可考虑，不等于本人承诺）。"""
    begin_immediate(conn)
    try:
        now = services_now(conn)
        inq = conn.execute("SELECT * FROM candidate_inquiries WHERE id=?", (inquiry_id,)).fetchone()
        if not inq:
            raise error(404, "INQUIRY_NOT_FOUND", "候选征询单不存在")
        if inq["status"] != "accepted":
            raise error(409, "NOT_ACCEPTED",
                        "只有员工已断言“可接”且断言仍有效的候选才能落成草稿班；"
                        "未答复是未知，不能当作同意",
                        current=_inquiry_dict(conn, inq, load_maps(conn)))
        if inq["assertion_id"]:
            a = conn.execute("SELECT * FROM candidate_assertions WHERE id=?",
                             (inq["assertion_id"],)).fetchone()
            if not a or not a["active"]:
                raise error(409, "ASSERTION_VOID",
                            "该候选所依据的断言已失效（声明撤回/更正或账号关闭），请重新征询",
                            current=_inquiry_dict(conn, inq, load_maps(conn)))
        if inq["linked_draft_shift_id"]:
            existing = conn.execute("SELECT * FROM shifts WHERE id=?",
                                    (inq["linked_draft_shift_id"],)).fetchone()
            if existing:
                raise error(409, "ALREADY_LINKED",
                            f"该征询已关联草稿班 {existing['code']}，无需重复创建",
                            current=_inquiry_dict(conn, inq, load_maps(conn)))
        code = f"CAND-{new_id()[:6].upper()}"
        sid = new_id("sh-")
        conn.execute(
            "INSERT INTO shifts(id,code,store_id,post_id,assignee_id,start_min,end_min,status,version,"
            "created_clock_min,updated_clock_min) VALUES(?,?,?,?,?,?,?,'draft',1,?,?)",
            (sid, code, inq["store_id"], inq["post_id"], inq["employee_id"],
             inq["start_min"], inq["end_min"], now, now))
        conn.execute(
            "UPDATE candidate_inquiries SET linked_draft_shift_id=? WHERE id=?", (sid, inquiry_id))
        from .services import add_event
        add_event(conn, type_="availability.inquiry_to_draft", actor=actor, clock_min=now,
                  request_id=inquiry_id, shift_id=sid,
                  message=f"征询 {inq['code']} 的“可接”断言落成草稿班 {code}；"
                          "断言不等于承诺，仍须员工本人确认且规则复核通过后才能发布",
                  payload={"inquiry_code": inq["code"], "shift_id": sid, "code": code})
        conn.commit()
        return _inquiry_dict(conn, conn.execute(
            "SELECT * FROM candidate_inquiries WHERE id=?", (inquiry_id,)).fetchone(),
            load_maps(conn), now)
    except Exception:
        conn.rollback()
        raise


# ================================================================ 一键演示剧本

def run_availability_showcase(conn: sqlite3.Connection) -> dict[str, Any]:
    """新周可用时间征集（断言协议）一键剧本。

    覆盖题目要求的全部场景：
    1. 样例员工 A 允许周二 9-13、周四 13-17（另含跨午夜段），排班员依次试三个候选班；
    2. 第二个候选答复前 A 更正声明撤掉周二：未正式接受的断言失效、待答复征询转“需重询”，
       已确认的周二草稿班仍可发布、责任保留，私人理由不出现在任何主管侧数据中；
    3. 同人双店请求（指纹含门店，换店必须重问）；跨午夜可用段；
    4. G 的邻里店后厨资格将到期，候选预检在班中到期处拦截；
    5. H 长期不答复：候选保持未知（过期≠拒绝），排班员标记缺员后转问他人；
    6. 关闭账号后旧断言不可重放，重新启用也不复活；
    7. 本人更正声明与主管发布同刻并发：事务串行化，责任不被私人日历删除。
    """
    import threading
    from . import services
    from .timeutil import at

    services.reseed(conn)
    lin = dict(conn.execute("SELECT * FROM employees WHERE id='emp-lin'").fetchone())
    A = dict(conn.execute("SELECT * FROM employees WHERE id='emp-a'").fetchone())
    H = dict(conn.execute("SELECT * FROM employees WHERE id='emp-h'").fetchone())

    week1 = 1
    t0 = at(7, 8)  # 第 1 周周一 08:00
    services.set_now(conn, t0)
    summary: dict[str, Any] = {"steps": []}

    def log(key: str, **kw: Any) -> None:
        summary["steps"].append({"key": key, "clock_min": services.get_now(conn), **kw})

    # ---- 1. 第一个候选：周二 9-11，30 分钟答复窗口
    iq_a = create_inquiry(conn, lin, {
        "employee_id": "emp-a", "week_index": week1, "store_id": "store-1",
        "post_id": "post-cash", "start_min": at(8, 9), "end_min": at(8, 11),
        "reply_window_min": 30})
    log("inquiry_tue_9_11", code=iq_a["code"], status=iq_a["status"])
    services.set_now(conn, t0 + 30)  # 员工在第 30 分钟答复
    reply_inquiry(conn, A, iq_a["id"], "accept", "可接")
    # 断言“可接”落草稿 + 本人承诺（断言 != 承诺）
    draft_a = inquiry_to_draft_shift(conn, lin, iq_a["id"])
    sid_a = draft_a["linked_draft_shift_id"]
    services.confirm_commitment(conn, A, sid_a, "我确认该班具体门店岗位时段")
    log("tue_draft_confirmed", shift_id=sid_a, inquiry=iq_a["code"])

    # ---- 2. 第二个候选答复前：A 更正声明，撤掉全部周二区间（保留周四与跨午夜）
    corrected = submit_statement(conn, A, {
        "week_index": week1,
        "windows": [
            {"start_min": at(10, 13), "end_min": at(10, 17)},      # 周四 13-17
            {"start_min": at(11, 22), "end_min": at(12, 6)},       # 周五 22 → 周六 06 跨午夜
        ],
        "note": "周二安排有变化（备注仅本人可见）"})
    log("statement_corrected",
        windows=[[w["start_min"], w["end_min"]] for w in corrected["statement"]["windows"]])
    iq_a_now = inquiry_detail(conn, iq_a["id"])
    log("old_assertion_voided", inquiry=iq_a["code"],
        assertion_active=iq_a_now["assertion"]["active"],
        void_reason=iq_a_now["assertion"]["void_reason"],
        # 关键：主管只看到中性原因码，看不到员工备注
        staff_visible_reason=iq_a_now["assertion"]["void_reason_text"])

    # 周二 11-13 的新征询：旧依据已失效，必须重新问，状态是未知而不是拒绝
    iq_b = create_inquiry(conn, lin, {
        "employee_id": "emp-a", "week_index": week1, "store_id": "store-1",
        "post_id": "post-cash", "start_min": at(8, 11), "end_min": at(8, 13),
        "reply_window_min": 30})
    log("re_inquire_tue_11_13", code=iq_b["code"], status=iq_b["status"])

    # 已确认的周二草稿班照常发布：私人日历变更不能静默删班
    pub = services.publish_shifts(conn, lin, [sid_a])
    log("tue_published_despite_correction",
        published=[s["code"] for s in pub["published"]], shift_id=sid_a)
    resp_a = conn.execute("SELECT * FROM responsibilities WHERE shift_id=?", (sid_a,)).fetchone()
    assert resp_a is not None and resp_a["assignee_id"] == "emp-a"

    # ---- 3. 第三个候选：周四 13-15（新声明仍覆盖），30 分钟答复；同范围再问复用断言
    t1 = t0 + 60
    services.set_now(conn, t1)
    iq_c = create_inquiry(conn, lin, {
        "employee_id": "emp-a", "week_index": week1, "store_id": "store-1",
        "post_id": "post-cash", "start_min": at(10, 13), "end_min": at(10, 15),
        "reply_window_min": 30})
    services.set_now(conn, t1 + 30)
    reply_inquiry(conn, A, iq_c["id"], "accept", "可接")
    iq_c_reuse = create_inquiry(conn, lin, {
        "employee_id": "emp-a", "week_index": week1, "store_id": "store-1",
        "post_id": "post-cash", "start_min": at(10, 13), "end_min": at(10, 15),
        "reply_window_min": 30})
    log("thu_reused", code=iq_c_reuse["code"], reused=iq_c_reuse["reused"], status=iq_c_reuse["status"])

    # ---- 4. 同人双店：同周二时段换门店 -> 不同指纹，必须重新征询
    iq_store2 = create_inquiry(conn, lin, {
        "employee_id": "emp-a", "week_index": week1, "store_id": "store-2",
        "post_id": "post-cash-2", "start_min": at(10, 13), "end_min": at(10, 15),
        "reply_window_min": 30})
    log("dual_store_new_inquiry", code=iq_store2["code"], reused=iq_store2["reused"],
        store=iq_store2["store_name"])
    reply_inquiry(conn, A, iq_store2["id"], "accept", "可接邻里店")

    # ---- 5. 跨午夜候选：周五 22:00 → 周六 06:00
    iq_cross = create_inquiry(conn, lin, {
        "employee_id": "emp-a", "week_index": week1, "store_id": "store-1",
        "post_id": "post-kitchen", "start_min": at(11, 22), "end_min": at(12, 6),
        "reply_window_min": 30})
    reply_inquiry(conn, A, iq_cross["id"], "accept", "跨午夜可接")
    log("cross_midnight_accepted", code=iq_cross["code"], range=iq_cross["range_text"])

    # ---- 6. 资格将到期：G 的邻里店后厨周三 12:00 到期，周三 10-13 候选预检拦截
    try:
        create_inquiry(conn, lin, {
            "employee_id": "emp-g", "week_index": week1, "store_id": "store-2",
            "post_id": "post-kitchen-2", "start_min": at(9, 10), "end_min": at(9, 13),
            "reply_window_min": 30})
        skill_block = None
    except Exception as exc:  # HTTPException
        skill_block = getattr(exc, "detail", {}).get("code")
    log("expiring_skill_blocked", code=skill_block)

    # ---- 7. H 长期不答复：未知，不是拒绝；过期后标记缺员
    iq_h = create_inquiry(conn, lin, {
        "employee_id": "emp-h", "week_index": week1, "store_id": "store-1",
        "post_id": "post-cash", "start_min": at(10, 13), "end_min": at(10, 15),
        "reply_window_min": 30})
    services.set_now(conn, t1 + 120)  # 超过答复窗口
    sweep_expired(conn)
    iq_h_expired = inquiry_detail(conn, iq_h["id"])
    log("no_reply_unknown_not_rejection", code=iq_h["code"], status=iq_h_expired["status"])
    close_inquiry(conn, lin, iq_h["id"], "STAFF_SHORTAGE")

    # H 补声明并接受另一候选，随后账号关闭：旧断言不可重放
    submit_statement(conn, H, {
        "week_index": week1,
        "windows": [{"start_min": at(10, 13), "end_min": at(10, 17)}]})
    iq_h2 = create_inquiry(conn, lin, {
        "employee_id": "emp-h", "week_index": week1, "store_id": "store-1",
        "post_id": "post-cash", "start_min": at(10, 15), "end_min": at(10, 17),
        "reply_window_min": 30})
    reply_inquiry(conn, H, iq_h2["id"], "accept", "可接")
    set_employee_active(conn, lin, "emp-h", False)
    try:
        create_inquiry(conn, lin, {
            "employee_id": "emp-h", "week_index": week1, "store_id": "store-1",
            "post_id": "post-cash", "start_min": at(10, 15), "end_min": at(10, 17),
            "reply_window_min": 30})
        replay_code = None
    except Exception as exc:
        replay_code = getattr(exc, "detail", {}).get("code")
    h_after_close = inquiry_detail(conn, iq_h2["id"])
    log("replay_after_close_blocked", code=replay_code,
        assertion_void_reason=h_after_close["assertion"]["void_reason"])
    set_employee_active(conn, lin, "emp-h", True)
    h_reactivated = inquiry_detail(conn, iq_h2["id"])
    iq_h_fresh = create_inquiry(conn, lin, {
        "employee_id": "emp-h", "week_index": week1, "store_id": "store-1",
        "post_id": "post-cash", "start_min": at(10, 15), "end_min": at(10, 17),
        "reply_window_min": 30})
    log("reactivation_fresh_inquiry", old_assertion_active=h_reactivated["assertion"]["active"],
        new_status=iq_h_fresh["status"], reused=iq_h_fresh["reused"])

    # ---- 8. 本人更正与主管发布同刻（2 轮并发，屏障同时放行）
    draft_c = inquiry_to_draft_shift(conn, lin, iq_c["id"])
    sid_c = draft_c["linked_draft_shift_id"]
    services.confirm_commitment(conn, A, sid_c, "确认周四班")
    race: list[dict[str, Any]] = []
    for rnd in range(2):
        barrier = threading.Barrier(2)
        out: dict[str, Any] = {}

        def do_correct() -> None:
            barrier.wait()
            try:
                submit_statement(conn, A, {
                    "week_index": week1,
                    "windows": [
                        {"start_min": at(10, 13), "end_min": at(10, 17)},
                        {"start_min": at(11, 22), "end_min": at(12, 6)},
                        {"start_min": at(10, 17), "end_min": at(10, 19)},  # 新增一段
                    ], "note": f"并发轮次 {rnd} 更正"})
                out["correct"] = "ok"
            except Exception as exc:  # 锁竞争失败也记录，不许出现半成品
                out["correct"] = getattr(exc, "detail", {}).get("code", str(exc))

        def do_publish() -> None:
            barrier.wait()
            try:
                r = services.publish_shifts(conn, lin, [sid_c])
                out["publish"] = "ok" if r["published"] else "skipped"
            except Exception as exc:
                out["publish"] = getattr(exc, "detail", {}).get("code", str(exc))

        t1 = threading.Thread(target=do_correct)
        t2 = threading.Thread(target=do_publish)
        t1.start(); t2.start(); t1.join(); t2.join()
        resp = conn.execute("SELECT assignee_id FROM responsibilities WHERE shift_id=?",
                            (sid_c,)).fetchone()
        race.append({"round": rnd + 1, **out,
                     "responsibility_preserved": bool(resp and resp["assignee_id"] == "emp-a")})
    log("correction_vs_publish_race", rounds=race)
    conn.commit()

    # ---- 9. 隐私终检：主管侧全部 payload 不含任何私人字段
    board = staff_board(conn, week1)
    raw = json_dumps(board)
    leak_tokens = ("家人复诊", "晚间课程", "家事处理", "周二安排有变化", "私人安排")
    summary["privacy_leak_found"] = [t for t in leak_tokens if t in raw]
    summary["board_employees"] = [
        {"name": e["name"], "statement_status": e["statement_status"],
         "window_count": e["window_count"],
         "obtained_ranges": [r["range_text"] for r in e["obtained_ranges"]],
         "inquiry_stats": e["inquiry_stats"]} for e in board["employees"]]
    summary["clock"] = services.clock_state(conn)
    summary["ok"] = not summary["privacy_leak_found"]
    return summary

def set_employee_active(conn: sqlite3.Connection, actor: dict[str, Any], employee_id: str,
                        active: bool) -> dict[str, Any]:
    begin_immediate(conn)
    try:
        emp = conn.execute("SELECT * FROM employees WHERE id=?", (employee_id,)).fetchone()
        if not emp:
            raise error(404, "EMPLOYEE_NOT_FOUND", "员工不存在")
        now = services_now(conn)
        conn.execute("UPDATE employees SET active=? WHERE id=?", (1 if active else 0, employee_id))
        if not active:
            voided = _void_assertions(conn, employee_id, "ACCOUNT_CLOSED", now)
            _supersede_voided_inquiries(conn, employee_id, None)
            cur = conn.execute(
                "UPDATE candidate_inquiries SET status='superseded', close_reason='ACCOUNT_CLOSED' "
                "WHERE employee_id=? AND status='pending'", (employee_id,))
            conn.execute("DELETE FROM sessions WHERE employee_id=?", (employee_id,))
        else:
            voided, cur = 0, None
        from .services import add_event
        add_event(conn, type_="availability.account_" + ("activated" if active else "closed"),
                  actor=actor, clock_min=now,
                  message=(f"员工 {emp['name']} 账号已关闭：历史断言全部归档不可复用，待答复征询标记需重询"
                           if not active else f"员工 {emp['name']} 账号重新启用；旧断言不复活，须重新征询与承诺"),
                  payload={"employee_id": employee_id, "active": active,
                           "voided_assertions": voided,
                           "superseded_inquiries": cur.rowcount if cur is not None else 0})
        conn.commit()
        return {"ok": True, "employee_id": employee_id, "active": active}
    except Exception:
        conn.rollback()
        raise


# ================================================================ 发布差异视图

def publish_diff(conn: sqlite3.Connection, week_index: int) -> dict[str, Any]:
    """征询 → 草稿 → 本人承诺 → 正式发布的逐班差异页（断言不等于承诺）。"""
    maps = load_maps(conn)
    now = services_now(conn)
    ws, we = _week_range(week_index)
    rows = []
    for inq in conn.execute(
            "SELECT * FROM candidate_inquiries WHERE week_index=? ORDER BY created_clock_min,rowid",
            (week_index,)).fetchall():
        d = _inquiry_dict(conn, inq, maps, now)
        shift = None
        commitment = None
        responsibility = None
        sid = inq["linked_draft_shift_id"]
        if sid:
            sh = conn.execute("SELECT * FROM shifts WHERE id=?", (sid,)).fetchone()
            if sh:
                shift = shift_dict(sh, maps)
                cmt = conn.execute(
                    "SELECT * FROM commitments WHERE shift_id=? AND employee_id=?",
                    (sid, inq["employee_id"])).fetchone()
                if cmt:
                    commitment = {
                        "status": cmt["status"],
                        "scope_matches": cmt["scope_hash"] == inq["scope_hash"] and cmt["status"] == "confirmed",
                        "confirmed_text": fmt_full(cmt["confirmed_clock_min"]),
                    }
                resp = conn.execute(
                    "SELECT * FROM responsibilities WHERE shift_id=?", (sid,)).fetchone()
                if resp:
                    responsibility = {"published_text": fmt_full(resp["published_clock_min"]),
                                      "source": resp["source"]}
        rows.append({
            "inquiry": d, "shift": shift, "commitment": commitment, "responsibility": responsibility,
            "stage": _stage(d, shift, commitment, responsibility),
        })
    return {"week_index": week_index, "rows": rows, "clock": now}


def _stage(inq: dict[str, Any], shift: dict[str, Any] | None,
           commitment: dict[str, Any] | None, responsibility: dict[str, Any] | None) -> str:
    if responsibility:
        return "published"
    if commitment and commitment.get("scope_matches"):
        return "confirmed_awaiting_publish"
    if shift:
        return "draft_awaiting_confirmation"
    if inq["status"] == "accepted":
        return "asserted_awaiting_draft"
    if inq["status"] == "pending":
        return "waiting_reply"
    return inq["status"]


# ================================================================ 正式发布/班次变更钩子

def on_publish_hook(conn: sqlite3.Connection, targets: list[sqlite3.Row | dict[str, Any]],
                    now: int) -> dict[str, int]:
    """正式发布后：对应断言归档（PUBLISHED），征询单关闭；已发布责任不受私人日历影响。"""
    closed = 0
    for raw in targets:
        sh = dict(raw)
        h = scope_hash(sh["store_id"], sh["post_id"], sh["start_min"], sh["end_min"])
        conn.execute(
            "UPDATE candidate_assertions SET active=0, voided_clock_min=?, void_reason='PUBLISHED' "
            "WHERE employee_id=? AND active=1 AND scope_hash=?",
            (now, sh["assignee_id"], h))
        cur = conn.execute(
            "UPDATE candidate_inquiries SET status='closed', close_reason='PUBLISHED' "
            "WHERE employee_id=? AND scope_hash=? AND status IN ('pending','accepted','superseded')",
            (sh["assignee_id"], h))
        closed += cur.rowcount
        if sh.get("id"):
            conn.execute(
                "UPDATE candidate_inquiries SET status='closed', close_reason='PUBLISHED', "
                "linked_draft_shift_id=COALESCE(linked_draft_shift_id,?) "
                "WHERE linked_draft_shift_id=? AND status IN ('pending','accepted','superseded')",
                (sh["id"], sh["id"]))
    return {"inquiries_closed": closed}


def on_shift_scope_changed_hook(conn: sqlite3.Connection, shift_id: str, now: int) -> int:
    """草稿班范围被修改：关联征询单旧断言失效，必须重新征询。"""
    cur = conn.execute(
        "UPDATE candidate_inquiries SET status='superseded', close_reason='SCOPE_CHANGED' "
        "WHERE linked_draft_shift_id=? AND status IN ('pending','accepted')", (shift_id,))
    conn.execute(
        "UPDATE candidate_assertions SET active=0, voided_clock_min=?, void_reason='SCOPE_CHANGED' "
        "WHERE inquiry_id IN (SELECT id FROM candidate_inquiries WHERE linked_draft_shift_id=?)",
        (now, shift_id))
    return cur.rowcount


def on_shift_deleted_hook(conn: sqlite3.Connection, shift_id: str) -> int:
    """草稿班被删除：关联征询单解除关联并回到“需重询”，断言归档。"""
    cur = conn.execute(
        "UPDATE candidate_inquiries SET status='superseded', close_reason='DRAFT_DELETED', "
        "linked_draft_shift_id=NULL WHERE linked_draft_shift_id=? "
        "AND status IN ('pending','accepted','superseded')", (shift_id,))
    return cur.rowcount
