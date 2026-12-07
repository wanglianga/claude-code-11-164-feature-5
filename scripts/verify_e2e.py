#!/usr/bin/env python3
"""星桥门店排班换班应用 —— 端到端验证脚本（仅用 Python 标准库）。

用法：
    python3 scripts/verify_e2e.py                 # 默认 http://127.0.0.1:8000
    BASE=http://127.0.0.1:8000 python3 scripts/verify_e2e.py

脚本会调用 POST /api/demo/reset 重置为种子数据，然后按题目剧本逐节验证：
  1. 种子规则：跨午夜 10h 边界、跨周 40h 拆分、技能班中到期；
  2. 规则引擎对临时违规草稿（休息不足/周工时/重叠）的拦截；
  3. F 对资格中途到期草稿的承诺 + 发布被规则拦截；
  4. R1：A/B 周一等长班互换，双方征询跨越 2 个公司日；同班争抢被 409；
  5. R2：A/C 周五等长班互换，窄范围锁与周一不相交，先行批准并原子生效；
  6. 周一拟接班改长到 A 周总 44h：旧同意失效 + 新同意后规则仍拦截；调整恢复+重同意后才放行；
  7. 单向代班 + 技能证据在批准时按当前有效期终判（先拦截后恢复放行）；
  8. 批准与撤回同刻并发 4 轮：恰好一方成功且状态/责任一致；
  9. 旧页回写：已批准后重复批准/撤回均 409 并返回当前状态；角色与鉴权；
  10. 现场接班：签到（迟到分钟）→ 员工不能确认 → 负责人双确认 → 在岗；未确认列待接；
  11. 追溯链与仪表盘；最后加载一键演示剧本，留下可浏览的 curated 状态。

退出码 0 = 全部断言通过。
"""
from __future__ import annotations

import json
import os
import sys
import threading
import urllib.error
import urllib.request

BASE = os.environ.get("BASE", "http://127.0.0.1:8000").rstrip("/")
PASSWORD = "demo1234"

PASS = 0
FAIL = 0
FAILURES: list[str] = []


def check(cond: bool, label: str, detail: object = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✅ {label}")
    else:
        FAIL += 1
        FAILURES.append(f"{label} :: {detail}")
        print(f"  ❌ {label}  | {detail}")


def TM(day: int, hour: int, minute: int = 0) -> int:
    """坐标构造：第 day 天（0=周一）HH:MM。"""
    return day * 1440 + hour * 60 + minute


def call(method: str, path: str, body: dict | None = None, token: str | None = None):
    url = BASE + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=40) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = raw
        return e.code, payload
    except Exception as e:  # 连接级错误
        return 0, {"_transport_error": repr(e)}


def detail_of(resp) -> dict:
    data = resp[1]
    if isinstance(data, dict) and isinstance(data.get("detail"), dict):
        return data["detail"]
    if isinstance(data, dict):
        return data
    return {"code": "UNKNOWN", "message": str(data)}


def login(employee_no: str) -> str:
    st, data = call("POST", "/api/auth/login", {"employee_no": employee_no, "password": PASSWORD})
    assert st == 200, f"登录 {employee_no} 失败: {st} {data}"
    return data["token"]


def section(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def main() -> int:
    print(f"验证目标：{BASE}")
    st, health = call("GET", "/api/health")
    check(st == 200 and health.get("ok") is True, "健康检查 /api/health", (st, health))

    lin0 = login("S001")
    st, data = call("POST", "/api/demo/reset", {}, lin0)
    check(st == 200 and data.get("ok") is True, "重置演示数据", (st, data))

    # reset 会清空 sessions，重新登录全部账号
    T = {no: login(no) for no in ("S001", "S002", "S003", "S101", "S102", "S103",
                                  "S104", "S105", "S106", "S107", "S108")}
    lin, zhou, chen = T["S001"], T["S002"], T["S003"]
    A, B, C, D, E, F = T["S101"], T["S102"], T["S103"], T["S104"], T["S105"], T["S106"]
    G, H = T["S107"], T["S108"]

    # 错误密码 / 无效 token
    st, data = call("POST", "/api/auth/login", {"employee_no": "S101", "password": "wrong"})
    check(st == 401 and detail_of((st, data))["code"] == "LOGIN_FAILED", "错误密码登录被拒", (st, data))
    st, _ = call("GET", "/api/swaps", token="bad-token")
    check(st == 401, "无效 token 访问被拒", st)

    st, clock = call("GET", "/api/clock", token=lin)
    check(st == 200 and clock["now_min"] == 480 and clock["now_text"] == "12-07 08:00",
          "公司时钟初始为周一 08:00（坐标480）", clock)

    # ------------------------------------------------------------ 1. 种子规则
    section("1. 种子数据中的规则演示：跨午夜休息 / 跨周工时 / 技能中途到期")
    st, wk = call("GET", "/api/schedule/week?week=0", token=lin)
    check(st == 200, "读取第 0 周班表", st)
    by_code = {s["code"]: s for s in wk["shifts"]}
    for code in ("W1-MON-A", "W1-MON-B", "W1-FRI-A", "W1-FRI-C", "W1-TUE-NIGHT-D",
                 "W1-WED-EVE-D", "W1-SUN-CROSS-E", "W1-EXPIRE-F", "W1-F-MON-K"):
        check(code in by_code, f"种子班次存在 {code}", "")

    expire = [i for i in wk["issues"] if i["code"] == "SKILL_EXPIRED_MIDSHIFT"
              and i["facts"].get("shift_code") == "W1-EXPIRE-F"]
    check(len(expire) == 1 and expire[0]["facts"]["expires_min"] == 3000
          and expire[0]["facts"]["end_min"] == 3240,
          "F 后厨技能周三02:00(3000)到期，未覆盖跨午夜班末 06:00(3240)",
          expire[0] if expire else "未找到")

    rest_bad = [i for i in wk["issues"] if i["code"] == "REST_TOO_SHORT"
                and i["facts"].get("shift_code") == "W1-TUE-NIGHT-D"
                and i["facts"].get("next_shift_code") == "W1-WED-EVE-D"]
    check(not rest_bad, "跨午夜夜班 06:00 → 晚班 16:00 间隔恰好 600 分钟（10h 边界）合法", rest_bad)

    em = wk["employee_minutes"]
    check(em["emp-e"]["0"] == 2400 and em["emp-e"]["1"] == 840,
          "E 跨周班按相交分钟拆分：周0=2400(含跨周120，恰好40h)，周1=840(含360)",
          em.get("emp-e"))
    check("跨周" in by_code["W1-SUN-CROSS-E"]["range_text"], "跨周班区间文本标注跨周",
          by_code["W1-SUN-CROSS-E"]["range_text"])
    check(by_code["W1-TUE-NIGHT-D"]["duration_min"] == 480
          and "跨午夜" in by_code["W1-TUE-NIGHT-D"]["range_text"],
          "跨午夜仍是一个 480 分钟班次（左闭右开）", by_code["W1-TUE-NIGHT-D"]["range_text"])
    check(wk["issue_counts"].get("SKILL_EXPIRED_MIDSHIFT") == 1,
          "周表问题计数仅含种子中预期的资格到期草稿", wk["issue_counts"])

    # ------------------------------------------------------------ 2. 临时违规
    section("2. 规则引擎对临时违规草稿的判定（休息/工时/重叠）")
    st, r = call("POST", "/api/schedule/shifts", {
        "post_id": "post-floor", "assignee_id": "emp-d",
        "start_min": TM(3, 8), "end_min": TM(3, 16)}, lin)
    check(st == 201, "创建 D 周四 08-16 草稿（与周三晚班间隔 480 分钟）", (st, r if st != 201 else ""))
    bad_rest_id = r["shift"]["id"] if st == 201 else None
    hit = [i for i in r.get("issues", []) if i["code"] == "REST_TOO_SHORT"
           and i["facts"].get("shift_id") == "sh-wed-eve-d"
           and i["facts"].get("next_shift_id") == bad_rest_id]
    check(bool(hit) and hit[0]["facts"]["gap_minutes"] == 480,
          "检出相邻休息仅 480 分钟（<600）", hit[0] if hit else r.get("issues"))
    st, _ = call("DELETE", f"/api/schedule/shifts/{bad_rest_id}", token=lin)
    check(st == 200, "删除休息违规测试草稿", st)

    st, r = call("POST", "/api/schedule/shifts", {
        "post_id": "post-cash", "assignee_id": "emp-e",
        "start_min": TM(5, 10), "end_min": TM(5, 11)}, lin)
    check(st == 201, "创建 E 周六 1 小时草稿（周0 将达 2460 分钟）", st)
    over_id = r["shift"]["id"]
    hit = [i for i in r.get("issues", []) if i["code"] == "WEEK_HOURS_EXCEEDED"
           and i["facts"].get("employee_id") == "emp-e"
           and i["facts"].get("minutes") == 2460]
    check(bool(hit), "检出 E 周0 工时 2460 > 2400（跨周累计口径）",
          [(i["code"], i["facts"]) for i in r.get("issues", [])])
    st, _ = call("DELETE", f"/api/schedule/shifts/{over_id}", token=lin)
    check(st == 200, "删除工时违规测试草稿", st)

    st, r = call("POST", "/api/schedule/shifts", {
        "post_id": "post-cash", "assignee_id": "emp-a",
        "start_min": TM(0, 10), "end_min": TM(0, 12)}, lin)
    check(st == 201, "创建 A 周一 10-12 草稿（与 09-17 正班重叠）", st)
    ov_id = r["shift"]["id"]
    hit = [i for i in r.get("issues", []) if i["code"] == "OVERLAP"
           and i["facts"].get("shift_id") == "sh-mon-a"
           and i["facts"].get("other_shift_id") == ov_id]
    check(bool(hit), "检出同一人重叠班（左闭右开，[600,720) 与 [540,1020) 相交）",
          [(i["code"], i["facts"]) for i in r.get("issues", [])])
    st, _ = call("DELETE", f"/api/schedule/shifts/{ov_id}", token=lin)
    check(st == 200, "删除重叠测试草稿", st)

    # F 确认资格中途到期的草稿 -> 发布必须被规则拦截
    st, r = call("POST", "/api/commitments/sh-expire-f/confirm", {"note": "我确认这个班"}, F)
    check(st == 200, "F 对 W1-EXPIRE-F 作出承诺（确认范围指纹）", (st, r))
    st, data = call("POST", "/api/schedule/publish", {"shift_ids": ["sh-expire-f"]}, lin)
    d = detail_of((st, data))
    check(st == 422 and d["code"] == "PUBLISH_RULE_VIOLATIONS"
          and any(i["code"] == "SKILL_EXPIRED_MIDSHIFT" for i in d.get("issues", [])),
          "资格中途到期的班次即使员工已确认，发布仍被规则拦截", (st, d.get("code"), d.get("issues")))

    # ------------------------------------------------------------ 4. R1 周一互换
    section("3. 剧本 R1：A/B 周一等长班互换，双方征询需 2 个公司日")
    call("POST", "/api/clock/set", {"now_min": 600}, lin)  # 周一 10:00
    st, r1 = call("POST", "/api/swaps", {
        "kind": "swap", "orig_shift_id": "sh-mon-a",
        "replacement_employee_id": "emp-b", "reverse_shift_id": "sh-mon-b"}, A)
    check(st == 201 and r1.get("code") == "SW-001" and r1["status"] == "consulting",
          "A 发起 R1（SW-001）双向换班", (st, r1.get("code") if isinstance(r1, dict) else r1))
    r1id = r1["id"]
    cmap = {c["employee_id"]: c for c in r1["consents"]}
    check(cmap["emp-a"]["status"] == "consented" and cmap["emp-b"]["status"] == "pending",
          "发起人 A 的提交即明确同意；B 尚待同意", [(c["employee_id"], c["status"]) for c in r1["consents"]])
    check(r1["lock_shift_ids"] == ["sh-mon-a", "sh-mon-b", "sh-tue-a", "sh-tue-b"],
          "窄范围锁 = 两个交换行 + 投影后两侧休息依赖（A周二、B周二）", r1["lock_shift_ids"])
    resp_now = {x["shift_id"]: x for x in r1["current_responsibility"]}
    check(resp_now["sh-mon-a"]["assignee_id"] == "emp-a"
          and resp_now["sh-mon-b"]["assignee_id"] == "emp-b",
          "征询期间原班责任不动（A 仍担 W1-MON-A，B 仍担 W1-MON-B）",
          {k: v["assignee_id"] for k, v in resp_now.items()})

    # 两申请争同一班
    st, data = call("POST", "/api/swaps", {
        "kind": "delegate", "orig_shift_id": "sh-mon-a",
        "replacement_employee_id": "emp-d", "requester_id": "emp-a"}, lin)
    d = detail_of((st, data))
    check(st == 409 and d["code"] == "SHIFT_LOCKED" and d.get("existing_code") == "SW-001",
          "第二申请争抢 W1-MON-A 被 409 拒绝并指出现有征询案", (st, d))

    # 无关人无权表态
    st, _ = call("POST", f"/api/swaps/{r1id}/consent", {"decision": "consent"}, C)
    check(st == 403, "非受影响人 C 不能对 R1 表态", st)

    call("POST", "/api/clock/set", {"now_min": 3480}, lin)  # 周三 10:00 = +2880 分钟 = 2 日
    st, r1b = call("POST", f"/api/swaps/{r1id}/consent", {"decision": "consent", "note": "我同意"}, B)
    check(st == 200, "B 在周三 10:00 同意 R1", (st, r1b))
    st, r1d = call("GET", f"/api/swaps/{r1id}", token=lin)
    cb = {c["employee_id"]: c for c in r1d["consents"]}["emp-b"]
    check(cb["status"] == "consented" and cb["decided_clock_min"] - r1d["created_clock_min"] == 2880,
          "R1 双方征询时间跨度恰好 2 个公司日（2880 分钟）",
          (r1d["created_clock_min"], cb["decided_clock_min"]))
    check(r1d["waiting_minutes"] is not None and r1d["waiting_minutes"] >= 2880,
          "列表/详情显示真实等待时长而非锁条数", r1d["waiting_minutes"])

    # ------------------------------------------------------------ 5. R2 周五先行
    section("4. 剧本 R2：A/C 周五等长班另换，锁范围与周一不相交，细范围先行完成")
    call("POST", "/api/clock/set", {"now_min": 3540}, lin)  # 周三 11:00
    st, r2 = call("POST", "/api/swaps", {
        "kind": "swap", "orig_shift_id": "sh-fri-a",
        "replacement_employee_id": "emp-c", "reverse_shift_id": "sh-fri-c"}, A)
    check(st == 201 and r2.get("code") == "SW-002", "A 发起 R2（SW-002）周五 A/C 互换", (st, r2))
    r2id = r2["id"]
    inter = set(r2["lock_shift_ids"]) & set(r1d["lock_shift_ids"])
    check(not inter, "R2 锁集合与 R1 锁集合不相交（周五依赖 vs 周一周二依赖）",
          {"r1": r1d["lock_shift_ids"], "r2": r2["lock_shift_ids"], "inter": sorted(inter)})
    check(r2["lock_shift_ids"] == ["sh-fri-a", "sh-fri-c", "sh-thu-a", "sh-thu-c"],
          "R2 锁 = 周五两班 + 周四两侧休息依赖", r2["lock_shift_ids"])
    call("POST", "/api/clock/set", {"now_min": 3545}, lin)
    st, _ = call("POST", f"/api/swaps/{r2id}/consent", {"decision": "consent"}, C)
    check(st == 200, "C 同意 R2", st)
    call("POST", "/api/clock/set", {"now_min": 3600}, lin)  # 周三 12:00
    st, r2a = call("POST", f"/api/swaps/{r2id}/approve", {"reason": "等长互换，规则满足"}, zhou)
    check(st == 200 and r2a["status"] == "approved", "主管批准 R2", (st, r2a.get("status") if isinstance(r2a, dict) else r2a))

    st, wk2 = call("GET", "/api/schedule/week?week=0", token=lin)
    bc2 = {s["code"]: s for s in wk2["shifts"]}
    check(bc2["W1-FRI-A"]["assignee_id"] == "emp-c"
          and bc2["W1-FRI-C"]["assignee_id"] == "emp-a",
          "R2 生效后周五两班当前计划责任人同时互换",
          (bc2["W1-FRI-A"]["assignee_name"], bc2["W1-FRI-C"]["assignee_name"]))
    st, tr = call("GET", "/api/schedule/shifts/sh-fri-a/trace", token=lin)
    hist_swap = [h for h in tr["history"] if h["change_type"] == "swap_effect"]
    check(len(hist_swap) == 1 and hist_swap[0]["old_employee_id"] == "emp-a"
          and hist_swap[0]["employee_id"] == "emp-c" and hist_swap[0]["ref_id"] == r2id,
          "W1-FRI-A 责任历史留下 swap_effect（A→C，关联 R2）", hist_swap)
    new_cmt = [c for c in tr["commitments"] if c["employee_id"] == "emp-c" and c["source"] == "swap"]
    check(bool(new_cmt), "新承担人 C 基于 R2 有效办理获得承诺记录", tr["commitments"])
    st, ev = call("GET", f"/api/audit?request_id={r2id}&limit=50", token=lin)
    types = [e["type"] for e in ev["events"]]
    check({"swap.created", "swap.consented", "swap.approved"} <= set(types),
          "R2 审计链含创建/同意/批准", types)
    appr_op = [e["operation_id"] for e in ev["events"] if e["type"] == "swap.approved"][0]
    check(hist_swap[0]["operation_id"] == appr_op,
          "批准事件与双方责任变更/历史共享同一 operation_id（一次有效办理）",
          (hist_swap[0]["operation_id"], appr_op))
    st, r1now = call("GET", f"/api/swaps/{r1id}", token=lin)
    mresp = {x["shift_id"]: x["assignee_id"] for x in r1now["current_responsibility"]}
    check(r1now["status"] == "consulting" and mresp["sh-mon-a"] == "emp-a" and mresp["sh-mon-b"] == "emp-b",
          "R2 先行完成不影响 R1：R1 仍征询，周一责任仍是原人", (r1now["status"], mresp))

    # ------------------------------------------------------------ 6. 44h 变体
    section("5. 周一拟接班改长到 A 周总 44h：旧同意不得放行，必须调整或拒绝")
    st, upd = call("PATCH", "/api/schedule/shifts/sh-mon-b",
                   {"start_min": 780, "end_min": 1500}, lin)  # 周一13:00 → 周二01:00（12h）
    check(st == 200, "排班员把 R1 拟接班 W1-MON-B 改为 12 小时（坐标 780–1500）", (st, upd))
    codes_inv = [r["code"] for r in upd.get("invalidated_requests", [])]
    check("SW-001" in codes_inv, "交换行变更自动作废 R1 既有同意", codes_inv)
    st, r1d2 = call("GET", f"/api/swaps/{r1id}", token=lin)
    cstat = {c["employee_id"]: c["status"] for c in r1d2["consents"]}
    check(cstat["emp-a"] == "stale" and cstat["emp-b"] == "stale" and r1d2["scope_dirty"] is True,
          "双方同意状态变为 stale，申请标记 scope_dirty", cstat)
    proj44 = [i for i in r1d2["projected"]["issues"] if i["code"] == "WEEK_HOURS_EXCEEDED"]
    check(bool(proj44) and proj44[0]["facts"]["employee_id"] == "emp-a"
          and proj44[0]["facts"]["minutes"] == 2640,
          "投影复核显示 A 周总 2640 分钟 = 44 小时（>40）",
          [(i["code"], i["facts"].get("employee_id"), i["facts"].get("minutes"))
           for i in r1d2["projected"]["issues"]])

    st, data = call("POST", f"/api/swaps/{r1id}/approve", {"reason": "尝试沿旧同意批准"}, zhou)
    d = detail_of((st, data))
    check(st == 409 and d["code"] == "CONSENTS_NOT_READY",
          "旧同意（stale）下主管批准被拒（同意门禁）", (st, d["code"]))
    st, r1chk = call("GET", f"/api/swaps/{r1id}", token=lin)
    mresp = {x["shift_id"]: x["assignee_id"] for x in r1chk["current_responsibility"]}
    check(r1chk["status"] == "consulting" and mresp["sh-mon-b"] == "emp-b",
          "被拒后 R1 仍征询，原班责任与旧 8h 快照未变", mresp)

    # 即便按新范围重新同意，规则门禁仍必须拦住 44h
    st, _ = call("POST", f"/api/swaps/{r1id}/consent", {"decision": "consent"}, A)
    check(st == 200, "A 按 12h 新范围重新同意", st)
    st, _ = call("POST", f"/api/swaps/{r1id}/consent", {"decision": "consent"}, B)
    check(st == 200, "B 按新范围重新同意", st)
    st, data = call("POST", f"/api/swaps/{r1id}/approve", {}, zhou)
    d = detail_of((st, data))
    check(st == 422 and d["code"] == "RULE_VIOLATIONS"
          and any(i["code"] == "WEEK_HOURS_EXCEEDED" and i["facts"]["minutes"] == 2640
                  for i in d.get("issues", [])),
          "重新同意后任何路线仍不得放行 44h：整周规则门禁拦截", (st, d["code"], d.get("issues")))

    # 调整恢复等长 8h -> 再次作废 -> 重新同意 -> 批准成功
    st, upd2 = call("PATCH", "/api/schedule/shifts/sh-mon-b",
                    {"start_min": 780, "end_min": 1260}, lin)
    check(st == 200 and any(r["code"] == "SW-001" for r in upd2.get("invalidated_requests", [])),
          "排班员把 W1-MON-B 调回 13-21（8h 等长），同意再次作废", st)
    call("POST", f"/api/swaps/{r1id}/consent", {"decision": "consent"}, A)
    call("POST", f"/api/swaps/{r1id}/consent", {"decision": "consent"}, B)
    st, r1ok = call("POST", f"/api/swaps/{r1id}/approve", {"reason": "恢复等长且规则通过"}, zhou)
    check(st == 200 and r1ok["status"] == "approved", "调整+重新同意后 R1 批准生效", (st, r1ok.get("status")))
    st, wk3 = call("GET", "/api/schedule/week?week=0", token=lin)
    bc3 = {s["code"]: s for s in wk3["shifts"]}
    check(bc3["W1-MON-A"]["assignee_id"] == "emp-b"
          and bc3["W1-MON-B"]["assignee_id"] == "emp-a",
          "R1 生效：周一 A/B 两班责任互换（最终责任）",
          (bc3["W1-MON-A"]["assignee_name"], bc3["W1-MON-B"]["assignee_name"]))
    st, trb = call("GET", "/api/schedule/shifts/sh-mon-b/trace", token=lin)
    hb = [h for h in trb["history"] if h["change_type"] == "swap_effect"]
    check(len(hb) == 1 and hb[0]["old_employee_id"] == "emp-b" and hb[0]["employee_id"] == "emp-a",
          "W1-MON-B 历史记录 B→A 的换班生效", hb)
    check(any(c["employee_id"] == "emp-a" and c["source"] == "swap" for c in trb["commitments"]),
          "A 对 W1-MON-B 留有换班来源承诺", trb["commitments"])

    # ------------------------------------------------------------ 7. 代班+技能终判
    section("6. 单向代班：批准时按当前岗位技能证据终判（中途改技能 -> 拦截 -> 恢复 -> 放行）")
    call("POST", "/api/clock/set", {"now_min": 540}, lin)  # 周一 09:00
    st, r3 = call("POST", "/api/swaps", {
        "kind": "delegate", "orig_shift_id": "sh-f-mon-k",
        "replacement_employee_id": "emp-d"}, F)
    check(st == 201 and r3.get("code") == "SW-003" and r3["kind"] == "delegate",
          "F 发起单向代班 SW-003（W1-F-MON-K → D）", (st, r3.get("code")))
    r3id = r3["id"]
    st, _ = call("POST", f"/api/swaps/{r3id}/consent", {"decision": "consent"}, D)
    check(st == 200, "拟接人 D 同意代班", st)
    st, cat = call("GET", "/api/catalog", token=lin)
    d_kitchen_skill = next(s for e in cat["employees"] if e["id"] == "emp-d"
                           for s in e["skills"] if s["post_id"] == "post-kitchen"
                           and s["valid_to_min"] is None)
    check(bool(d_kitchen_skill), "找到 D 的长期后厨技能记录", d_kitchen_skill)
    skid = d_kitchen_skill["id"]
    st, _ = call("PATCH", f"/api/skills/{skid}", {"valid_to_min": 700}, lin)  # 周一11:40 失效，班 10-14
    check(st == 200, "排班员把 D 后厨技能有效期改到周一 11:40（班中到期）", st)
    st, r3d = call("GET", f"/api/swaps/{r3id}", token=lin)
    skill_issues = [i for i in r3d["projected"]["issues"] if i["code"].startswith("SKILL")]
    check(bool(skill_issues), "R3 投影复核出现岗位技能覆盖问题",
          [(i["code"], i["facts"].get("shift_code")) for i in r3d["projected"]["issues"]])
    st, data = call("POST", f"/api/swaps/{r3id}/approve", {}, zhou)
    d = detail_of((st, data))
    check(st == 422 and d["code"] == "RULE_VIOLATIONS"
          and any(i["code"].startswith("SKILL") for i in d.get("issues", [])),
          "技能证据在批准时刻终判：代班被拦截（不能只看创建时资格）", (st, d["code"]))
    st, r3chk = call("GET", f"/api/swaps/{r3id}", token=lin)
    fr = {x["shift_id"]: x["assignee_id"] for x in r3chk["current_responsibility"]}
    check(r3chk["status"] == "consulting" and fr["sh-f-mon-k"] == "emp-f",
          "拦截后代班未生效，W1-F-MON-K 责任仍是 F", fr)
    st, _ = call("PATCH", f"/api/skills/{skid}", {"valid_to_min": None}, lin)
    check(st == 200, "恢复 D 后厨技能长期有效", st)
    st, r3ok = call("POST", f"/api/swaps/{r3id}/approve", {}, zhou)
    check(st == 200 and r3ok["status"] == "approved", "技能恢复后 R3 批准生效", (st, r3ok.get("status")))
    st, trf = call("GET", "/api/schedule/shifts/sh-f-mon-k/trace", token=lin)
    hf = [h for h in trf["history"] if h["change_type"] == "swap_effect"]
    check(len(hf) == 1 and hf[0]["old_employee_id"] == "emp-f" and hf[0]["employee_id"] == "emp-d",
          "代班原子生效：W1-F-MON-K 责任 F→D", hf)

    # ------------------------------------------------------------ 8. 竞争同刻
    section("7. 撤回/关闭确定性路径 + 批准与撤回同刻并发（4 轮）")
    # 7a 确定性：B 把周六后厨班代给备用 H -> H 同意后撤回 -> 主管批准被拒 -> B 关闭申请
    call("POST", "/api/clock/set", {"now_min": 1200}, lin)
    st, wd = call("POST", "/api/swaps", {
        "kind": "delegate", "orig_shift_id": "sh-sat-b", "replacement_employee_id": "emp-h"}, B)
    check(st == 201, "B 发起撤回用例代班（W1-SAT-B → H）", (st, wd if st != 201 else ""))
    wdid = wd["id"]
    st, _ = call("POST", f"/api/swaps/{wdid}/consent", {"decision": "consent"}, H)
    check(st == 200, "H 同意", st)
    st, r = call("POST", f"/api/swaps/{wdid}/consent", {"decision": "withdraw", "note": "我改主意"}, H)
    h_consent = next((c for c in r.get("consents", []) if c["employee_id"] == "emp-h"), None) if st == 200 else None
    check(st == 200 and h_consent is not None and h_consent["status"] == "withdrawn",
          "H 撤回尚未生效的同意", (st, h_consent))
    st, data = call("POST", f"/api/swaps/{wdid}/approve", {}, zhou)
    check(st == 409 and detail_of((st, data))["code"] == "CONSENTS_NOT_READY",
          "存在撤回同意时主管不能批准", (st, detail_of((st, data)).get("code")))
    st, r = call("POST", f"/api/swaps/{wdid}/cancel", {"reason": "双方再商量"}, B)
    check(st == 200 and r["status"] == "cancelled", "发起人关闭征询案，锁释放，原班责任不变", (st, r.get("status")))
    st, trs = call("GET", "/api/schedule/shifts/sh-sat-b/trace", token=lin)
    check(all(h["change_type"] != "swap_effect" for h in trs["history"]),
          "关闭的申请未产生任何责任变更历史", trs["history"])

    # 7b 并发：C 的四个班分别代给无班的备用 G，每轮同时 批准 / 撤回
    race_shifts = ["sh-mon-c", "sh-tue-c", "sh-wed-c", "sh-thu-c"]
    race_outcomes = []
    for i, sid in enumerate(race_shifts):
        call("POST", "/api/clock/set", {"now_min": 1300 + i}, lin)
        st, rr = call("POST", "/api/swaps", {
            "kind": "delegate", "orig_shift_id": sid, "replacement_employee_id": "emp-g"}, C)
        check(st == 201, f"[race{i+1}] C 就 {sid} 发起代班给 G", (st, rr if st != 201 else rr))
        rid = rr["id"]
        st, _ = call("POST", f"/api/swaps/{rid}/consent", {"decision": "consent"}, G)
        check(st == 200, f"[race{i+1}] G 先同意", st)
        barrier = threading.Barrier(2)
        out: dict = {}

        def do_approve():
            barrier.wait()
            out["approve"] = call("POST", f"/api/swaps/{rid}/approve", {}, zhou)

        def do_withdraw():
            barrier.wait()
            out["withdraw"] = call("POST", f"/api/swaps/{rid}/consent",
                                   {"decision": "withdraw"}, G)

        t1 = threading.Thread(target=do_approve)
        t2 = threading.Thread(target=do_withdraw)
        t1.start(); t2.start(); t1.join(); t2.join()
        sa, da = out["approve"]
        sw, dw = out["withdraw"]
        st, final = call("GET", f"/api/swaps/{rid}", token=lin)
        ap_won = sa == 200
        wd_won = sw == 200
        race_outcomes.append((rr["code"], ap_won, wd_won))
        check(ap_won != wd_won,
              f"[race{i+1}] 批准({sa}/{detail_of((sa,da)).get('code')}) 与撤回({sw}/{detail_of((sw,dw)).get('code')}) 恰好一方成功",
              (sa, sw, da, dw))
        resp = next(x for x in final["current_responsibility"] if x["shift_id"] == sid)
        gc = next(c for c in final["consents"] if c["employee_id"] == "emp-g")
        if ap_won:
            check(final["status"] == "approved" and resp["assignee_id"] == "emp-g"
                  and gc["status"] == "consented" and sw == 409,
                  f"[race{i+1}] 批准先提交：申请已生效、责任归 G、撤回被拒(409)",
                  (final["status"], resp["assignee_id"], gc["status"], sw))
        else:
            check(final["status"] == "consulting" and resp["assignee_id"] == "emp-c"
                  and gc["status"] == "withdrawn" and sa == 409
                  and detail_of((sa, da))["code"] == "CONSENTS_NOT_READY",
                  f"[race{i+1}] 撤回先提交：同意已撤回、申请仍征询、责任仍归 C、批准被拒",
                  (final["status"], resp["assignee_id"], gc["status"], sa, detail_of((sa, da)).get("code")))
    print("  并发轮次结果（批准胜/撤回胜）：", race_outcomes)

    # ------------------------------------------------------------ 9. 旧页回写
    section("8. 旧页面回写：已批准申请上的重复批准/撤回一律 409 并回当前状态")
    st, ro = call("POST", "/api/swaps", {
        "kind": "delegate", "orig_shift_id": "sh-wed-b", "replacement_employee_id": "emp-h"}, B)
    check(st == 201 and ro.get("code", "").startswith("SW-"), "B 发起 ROLD（W1-WED-B → H）", (st, ro.get("code")))
    roid = ro["id"]
    call("POST", f"/api/swaps/{roid}/consent", {"decision": "consent"}, H)
    st, _ = call("POST", f"/api/swaps/{roid}/approve", {}, zhou)
    check(st == 200, "主管批准 ROLD", st)
    st, data = call("POST", f"/api/swaps/{roid}/approve", {}, zhou)
    d = detail_of((st, data))
    check(st == 409 and d["code"] == "REQUEST_NOT_CONSULTING"
          and d.get("current", {}).get("status") == "approved",
          "旧页重复批准被 409 拒绝，响应带回最新 approved 快照", (st, d.get("code")))
    st, data = call("POST", f"/api/swaps/{roid}/consent", {"decision": "withdraw"}, F)
    d = detail_of((st, data))
    check(st == 409 and d["code"] == "REQUEST_NOT_CONSULTING",
          "批准后旧页撤回同意被 409：不能靠取消/撤回倒回实际值班", (st, d.get("code")))
    st, data = call("POST", f"/api/swaps/{roid}/approve", {}, A)
    check(st == 403 and detail_of((st, data))["code"] == "FORBIDDEN_ROLE",
          "员工身份调用主管批准接口被 403", st)

    # ------------------------------------------------------------ 10. 现场接班
    section("9. 现场接班与发布计划分离：签到 + 负责人双确认才变在岗人")
    call("POST", "/api/clock/set", {"now_min": TM(1, 22, 30)}, lin)  # 周二 22:30，夜班 22:00 开始
    st, board = call("GET", "/api/site/board?day=1", token=chen)
    night = next(e for e in board["entries"] if e["id"] == "sh-tue-night-d")
    check(night["site_status"] == "awaiting" and night["expected"]["assignee_id"] == "emp-d"
          and night["actual_employee"] is None and night["ongoing_now"] is True,
          "夜班进行中但未交接：现场责任列=待接，计划预计接人=D",
          {k: night.get(k) for k in ("site_status", "actual_employee", "ongoing_now")})
    st, cb = call("POST", "/api/site/checkin", {"shift_id": "sh-tue-night-d"}, D)
    check(st == 200, "D 本人接班签到", (st, cb))
    ne = next(e for e in cb["entries"] if e["id"] == "sh-tue-night-d")
    check(ne["site_status"] == "checked_in" and ne["late_minutes"] == 30 and ne["on_duty"] is False,
          "签到记录迟到 30 分钟；未经负责人确认仍不算在岗（现场列未完成）",
          (ne["site_status"], ne["late_minutes"], ne["on_duty"]))
    st, data = call("POST", "/api/site/confirm", {"shift_id": "sh-tue-night-d"}, D)
    check(st == 403 and detail_of((st, data))["code"] == "FORBIDDEN_ROLE",
          "接班员工不能自己完成负责人确认（双方确认分权）", st)
    st, cf = call("POST", "/api/site/confirm", {"shift_id": "sh-tue-night-d"}, chen)
    check(st == 200, "现场负责人陈岸确认实际交接", st)
    ne2 = next(e for e in cf["entries"] if e["id"] == "sh-tue-night-d")
    check(ne2["site_status"] == "completed" and ne2["actual_employee"]["id"] == "emp-d"
          and ne2["on_duty"] is True,
          "双确认后 D 成为现场在岗人", (ne2["site_status"], ne2["actual_employee"], ne2["on_duty"]))
    st, od = call("GET", "/api/site/on-duty", token=chen)
    check(any(e["id"] == "sh-tue-night-d" for e in od["on_duty"]),
          "在岗列表包含跨午夜夜班 D", [e["id"] for e in od["on_duty"]])
    st, data = call("POST", "/api/site/checkin", {"shift_id": "sh-tue-night-d"}, D)
    check(st == 409 and detail_of((st, data))["code"] == "ALREADY_HANDED_OVER",
          "已完成交接的班重复签到被拒", st)

    call("POST", "/api/clock/set", {"now_min": TM(2, 17)}, lin)  # 周三 17:00，EVE 班 16:00 开始
    st, b2 = call("GET", "/api/site/board?day=2", token=chen)
    eve = next(e for e in b2["entries"] if e["id"] == "sh-wed-eve-d")
    check(eve["site_status"] == "awaiting" and eve["expected"]["assignee_id"] == "emp-d"
          and eve["ongoing_now"] is True,
          "迟到/未交接场景：计划显示预计接人 D，现场责任仍列待接", eve["site_status"])

    # ------------------------------------------------------------ 11. 追溯/仪表
    section("10. 全局追溯与仪表盘")
    st, evall = call("GET", "/api/audit?limit=300", token=lin)
    check(st == 200 and len(evall["events"]) > 30, "审计事件流可查询且数量充足", len(evall.get("events", [])))
    have = {e["type"] for e in evall["events"]}
    check({"system.seed", "schedule.shift_created", "schedule.shift_deleted",
           "commitment.confirmed", "swap.created", "swap.consented", "swap.withdrew",
           "swap.cancelled", "swap.approved", "site.checkin", "site.handover_confirmed"} <= have,
          "追溯流覆盖计划/承诺/征询/同意/撤回/关闭/批准/现场交接各环节", sorted(have))
    st, dash = call("GET", "/api/dashboard", token=lin)
    check(st == 200 and "counts" in dash and "active_requests" in dash,
          "仪表盘聚合时钟/计数/进行中申请/在岗", dash.get("counts"))

    # ------------------------------------------------------------ 终态：一键剧本
    section("11. 恢复为一键演示剧本状态（供界面浏览）")
    st, sc = call("POST", "/api/demo/showcase", {}, lin)
    check(st == 200 and sc["r1"]["code"] == "SW-001" and sc["r1"]["status"] == "consulting"
          and sc["r2"]["code"] == "SW-002" and sc["r2"]["status"] == "approved",
          "演示剧本生成 R1 征询中（2日征询）+ R2 已生效", sc)
    lin2 = login("S001")  # showcase 重置了 sessions
    st, lst = call("GET", "/api/swaps", token=lin2)
    check(st == 200 and len(lst["requests"]) == 2, "剧本态恰有 R1/R2 两案",
          [r["code"] for r in lst.get("requests", [])])
    r1f = next(r for r in lst["requests"] if r["code"] == "SW-001")
    check(r1f["waiting_minutes"] is not None and r1f["consents"][1]["status"] == "consented",
          "剧本态 R1 展示真实等待与双方同意", r1f["waiting_minutes"])

    print("\n" + "#" * 78)
    print(f"验证完成：PASS={PASS}  FAIL={FAIL}")
    if FAILURES:
        print("失败项：")
        for f in FAILURES:
            print("  -", f)
    print("#" * 78)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
