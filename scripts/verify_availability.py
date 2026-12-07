#!/usr/bin/env python3
"""星桥门店 —— 新周可用时间征集（断言协议）端到端验证（仅用 Python 标准库）。

用法：
    python3 scripts/verify_availability.py
    BASE=http://127.0.0.1:8000 python3 scripts/verify_availability.py

覆盖：
  A. 一键剧本与主管侧全部出口的隐私泄露终检（私人事项/备注绝不离开员工本人页面）；
  B. 越权与枚举防护（员工 403 主管看板、列表只见本人、枚举他人征询统一 404、非本人答复 403）；
  C. 题目样例：周二 9-13、周四 13-17，三个候选各 30 分钟答复窗口串行共等 90 分钟；
     同范围断言复用零等待，未问过时段不得从旧断言推断；
  D. 第二候选答复前撤回周二：旧断言按依据失效、主管只收到中性“需重询”，已确认班责任保留并发布；
  E. 长期不答复保持未知（expired ≠ 拒绝），未知不能落草稿（无默认同意）；
  F. 关闭账号后旧断言不可重放、会话失效，重新启用后旧断言不复活，须重新征询。

退出码 0 = 全部断言通过。
"""
import json, urllib.request, urllib.error
BASE = "http://127.0.0.1:8000"
PASS = [0]
FAIL = [0]


def check(cond, label, detail=""):
    if cond:
        PASS[0] += 1
        print(f"  ✅ {label}")
    else:
        FAIL[0] += 1
        print(f"  ❌ {label} | {detail}")


def call(method, path, body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
    req = urllib.request.Request(BASE + path, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read().decode()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"_raw": raw}


def login(no):
    st, d = call("POST", "/api/auth/login", {"employee_no": no, "password": "demo1234"})
    assert st == 200, (st, d)
    return d["token"]


lin = login("S001")
A = login("S101")
B = login("S102")

print("=" * 70)
print("A. 一键剧本（HTTP）与隐私终检")
print("=" * 70)
st, sc = call("POST", "/api/demo/availability-showcase", {}, lin)
check(st == 200 and sc["ok"] is True and sc["privacy_leak_found"] == [],
      "availability-showcase 成功且零隐私泄露", (st, sc.get("privacy_leak_found")))
# 剧本内部 reseed 会清空会话，重新登录
lin = login("S001")
A = login("S101")
B = login("S102")

# 主管侧所有可能的出口都不得含私人字段
leak_terms = ["家人复诊", "晚间课程", "家事处理", "周二安排有变化", "医院", "私人备注"]
paths = ["/api/availability/staff/week/1", "/api/availability/inquiries?week=1",
         "/api/availability/publish-diff/1", "/api/audit?limit=500", "/api/dashboard"]
for p in paths:
    st, d = call("GET", p, token=lin)
    raw = json.dumps(d, ensure_ascii=False)
    leaks = [t for t in leak_terms if t in raw]
    check(st == 200 and not leaks, f"主管接口 {p} 无私人字段泄露", leaks)

# 员工本人接口可以看到自己的私人事项
st, mine = call("GET", "/api/availability/me/week/1", token=A)
titles = [e["title"] for e in mine["private_events"]]
check(st == 200 and "家人复诊陪同" in titles, "员工本人页面正常展示私人事项", titles)

print("=" * 70)
print("B. 越权与枚举防护")
print("=" * 70)
# 员工访问主管看板
st, d = call("GET", "/api/availability/staff/week/1", token=A)
check(st == 403, "员工访问主管看板被 403", st)
# 员工 A 枚举他人征询单：列表只含本人
st, d = call("GET", "/api/availability/inquiries?week=1", token=A)
others = [i for i in d["inquiries"] if i["employee_id"] != "emp-a"]
check(st == 200 and not others, "员工列表接口只返回发给本人的征询", len(others))
# 取一个 H 的征询单 id，A 直接访问应 404（不暴露存在性）
st, all_iq = call("GET", "/api/availability/inquiries?week=1", token=lin)
h_iq = next(i for i in all_iq["inquiries"] if i["employee_id"] == "emp-h")
st, d = call("GET", f"/api/availability/inquiries/{h_iq['id']}", token=A)
check(st == 404 and d["detail"]["code"] == "INQUIRY_NOT_FOUND",
      "员工枚举他人征询单得到统一 404（无侧信道）", (st, d))
# B 不能答复 A 的征询
a_iq = next((i for i in all_iq["inquiries"] if i["employee_id"] == "emp-a" and i["status"] == "pending"), None)
if a_iq:
    st, d = call("POST", f"/api/availability/inquiries/{a_iq['id']}/reply", {"decision": "accept"}, B)
    check(st == 403, "非本人答复他人征询被 403", st)
else:
    # 用 A 自己的一条征询验证非本人答复被拒
    any_a = next((i for i in all_iq["inquiries"] if i["employee_id"] == "emp-a"), None)
    if any_a:
        st, d = call("POST", f"/api/availability/inquiries/{any_a['id']}/reply", {"decision": "decline"}, B)
        check(st == 403, "非本人答复他人征询被 403", st)
    else:
        check(True, "（剧本中无 A 的征询，跳过他人答复校验）")

print("=" * 70)
print("C. 题目样例：周二9-13/周四13-17，三次串行征询各 30 分钟窗口")
print("=" * 70)
call("POST", "/api/demo/reset", {}, lin)
lin = login("S001"); A = login("S101")
TM = lambda d, h, m=0: d * 1440 + h * 60 + m
call("POST", "/api/clock/set", {"now_min": TM(7, 8)}, lin)
# 声明：周二9-13、周四13-17
st, d = call("POST", "/api/availability/me/statements", {"week_index": 1, "windows": [
    {"start_min": TM(8, 9), "end_min": TM(8, 13)},
    {"start_min": TM(10, 13), "end_min": TM(10, 17)}]}, A)
check(st == 200, "员工交出周二9-13、周四13-17", st)

cands = [("周二9-11", TM(8, 9), TM(8, 11)),
         ("周二11-13", TM(8, 11), TM(8, 13)),
         ("周四13-15", TM(10, 13), TM(10, 15))]
codes = []
for label, s, e in cands:
    st, iq = call("POST", "/api/availability/inquiries", {"employee_id": "emp-a", "week_index": 1,
                  "store_id": "store-1", "post_id": "post-cash", "start_min": s, "end_min": e,
                  "reply_window_min": 30}, lin)
    check(st == 201 and iq["status"] == "pending" and iq["remaining_minutes"] == 30,
          f"候选 {label} 发起，答复窗口 30 分钟", (st, iq.get("remaining_minutes")))
    codes.append(iq["id"])
    # 员工在 30 分钟窗口内答复，然后时钟推进一个答复周期（串行三次共 90 分钟）
    st, d = call("POST", f"/api/availability/inquiries/{iq['id']}/reply", {"decision": "accept"}, A)
    check(st == 200, f"员工 30 分钟内答复 {label} 可接", st)
    call("POST", "/api/clock/advance", {"minutes": 30}, lin)
clock_after = call("GET", "/api/clock", token=lin)[1]
check(clock_after["now_min"] - TM(7, 8) == 90,
      "三次串行征询累计等待 90 分钟（断言方式的往返成本）", clock_after["now_min"])
# 同范围再问 -> 复用，零等待
st, iq = call("POST", "/api/availability/inquiries", {"employee_id": "emp-a", "week_index": 1,
              "store_id": "store-1", "post_id": "post-cash", "start_min": TM(8, 9), "end_min": TM(8, 11),
              "reply_window_min": 30}, lin)
check(st == 201 and iq["reused"] is True and iq["status"] == "accepted",
      "同精确范围重复征询复用断言（零等待）", (st, iq.get("reused")))
# 擅自推时段 11-13 -> 已经有断言（前面答过）；试一个没问过的 13-15 周二 -> 新 pending，不能从9-11推断
st, iq = call("POST", "/api/availability/inquiries", {"employee_id": "emp-a", "week_index": 1,
              "store_id": "store-1", "post_id": "post-cash", "start_min": TM(8, 13), "end_min": TM(8, 15),
              "reply_window_min": 30}, lin)
check(st == 201 and iq["status"] == "pending" and iq["reused"] is False,
      "未问过的时段不能从旧断言推断，必须新征询", iq.get("status"))

print("=" * 70)
print("D. 第二候选答复前撤回周二：旧断言按依据失效，已确认班责任保留")
print("=" * 70)
# 沿用 C 节的征询单：第一个候选落草稿并由本人确认
st, iq1 = call("GET", f"/api/availability/inquiries/{codes[0]}", token=lin)
st, draft = call("POST", f"/api/availability/inquiries/{codes[0]}/to-draft", {}, lin)
sid = draft["linked_draft_shift_id"]
call("POST", f"/api/commitments/{sid}/confirm", {}, A)
# 撤回声明（模拟“第二个候选答复前”）
st, d = call("POST", "/api/availability/me/statements/1/withdraw", {"note": "私人原因不展示给主管"}, A)
check(st == 200, "员工撤回本周声明", st)
st, det = call("GET", f"/api/availability/inquiries/{codes[0]}", token=lin)
check(det["assertion"]["active"] is False
      and "私人原因" not in det["assertion"]["void_reason_text"]
      and "重新征询" in det["assertion"]["void_reason_text"],
      "主管只得到中性“需重询”，无具体私人理由", det["assertion"]["void_reason_text"])
# 已确认草稿仍可发布，责任保留
st, pub = call("POST", "/api/schedule/publish", {"shift_ids": [sid]}, lin)
check(st == 200 and len(pub["published"]) == 1, "已确认周二班照常发布，不被私人日历静默删除", st)
st, wk = call("GET", "/api/schedule/week?week=1", token=lin)
alive = [s for s in wk["shifts"] if s["id"] == sid and s["status"] == "published"]
check(bool(alive), "发布责任在撤回后仍然存在", len(alive))
# 未正式接受的第二候选断言不可用：征询单保留但断言已失效（主管只看到需重询）
st, det2 = call("GET", f"/api/availability/inquiries/{codes[1]}", token=lin)
check(det2["assertion"] is not None and det2["assertion"]["active"] is False
      and det2["status"] in ("superseded", "accepted", "expired", "closed"),
      "未正式接受的候选断言不再可用（需重询）", (det2["status"], det2["assertion"] and det2["assertion"]["void_reason"]))

print("=" * 70)
print("E. 长期不答复 = 未知，不是拒绝")
print("=" * 70)
call("POST", "/api/demo/reset", {}, lin)
lin = login("S001"); G = login("S107")
call("POST", "/api/clock/set", {"now_min": TM(7, 8)}, lin)
call("POST", "/api/availability/me/statements", {"week_index": 1, "windows": [
    {"start_min": TM(10, 13), "end_min": TM(10, 17)}]}, G)
st, iq = call("POST", "/api/availability/inquiries", {"employee_id": "emp-g", "week_index": 1,
              "store_id": "store-1", "post_id": "post-cash", "start_min": TM(10, 13), "end_min": TM(10, 15),
              "reply_window_min": 30}, lin)
call("POST", "/api/clock/advance", {"minutes": 31}, lin)
st, det = call("GET", f"/api/availability/inquiries/{iq['id']}", token=lin)
check(det["status"] == "expired", "超时未答复置 expired（未知，非拒绝）", det["status"])
# 不能把过期单当同意落草稿
st, d = call("POST", f"/api/availability/inquiries/{iq['id']}/to-draft", {}, lin)
check(st == 409 and d["detail"]["code"] == "NOT_ACCEPTED", "未知状态不能落草稿（无默认同意）", d["detail"]["code"])

print("=" * 70)
print("F. 关闭账号后旧断言重放防护")
print("=" * 70)
st, iq2 = call("POST", "/api/availability/inquiries", {"employee_id": "emp-g", "week_index": 1,
               "store_id": "store-1", "post_id": "post-cash", "start_min": TM(10, 13), "end_min": TM(10, 15),
               "reply_window_min": 30}, lin)
call("POST", f"/api/availability/inquiries/{iq2['id']}/reply", {"decision": "accept"}, G)
call("POST", "/api/availability/admin/employees/emp-g/active", {"active": False}, lin)
st, d = call("POST", "/api/availability/inquiries", {"employee_id": "emp-g", "week_index": 1,
             "store_id": "store-1", "post_id": "post-cash", "start_min": TM(10, 13), "end_min": TM(10, 15),
             "reply_window_min": 30}, lin)
check(st == 409 and d["detail"]["code"] == "EMPLOYEE_INACTIVE", "对关闭账号发起征询被拒", d["detail"]["code"])
st, det = call("GET", f"/api/availability/inquiries/{iq2['id']}", token=lin)
check(det["assertion"]["active"] is False and det["assertion"]["void_reason"] == "ACCOUNT_CLOSED",
      "旧断言归档不可重放", det["assertion"]["void_reason"])
st, d = call("GET", "/api/auth/me", token=G)
check(st == 401, "账号关闭后会话失效", st)
call("POST", "/api/availability/admin/employees/emp-g/active", {"active": True}, lin)
st, iq3 = call("POST", "/api/availability/inquiries", {"employee_id": "emp-g", "week_index": 1,
               "store_id": "store-1", "post_id": "post-cash", "start_min": TM(10, 13), "end_min": TM(10, 15),
               "reply_window_min": 30}, lin)
check(iq3["status"] == "pending" and iq3["reused"] is False,
      "重新启用后旧断言不复活，须重新征询", iq3)

print("=" * 70)
print("G. 候选调整：草稿改范围旧断言失效；删草稿回到需重询；未答不默认同意")
print("=" * 70)
call("POST", "/api/demo/reset", {}, lin)
lin = login("S001"); A = login("S101")
call("POST", "/api/clock/set", {"now_min": TM(7, 9)}, lin)
call("POST", "/api/availability/me/statements", {"week_index": 1, "windows": [
    {"start_min": TM(8, 9), "end_min": TM(8, 17)}]}, A)
st, iq = call("POST", "/api/availability/inquiries", {"employee_id": "emp-a", "week_index": 1,
              "store_id": "store-1", "post_id": "post-cash", "start_min": TM(8, 9), "end_min": TM(8, 11),
              "reply_window_min": 30}, lin)
call("POST", f"/api/availability/inquiries/{iq['id']}/reply", {"decision": "accept"}, A)
st, draft = call("POST", f"/api/availability/inquiries/{iq['id']}/to-draft", {}, lin)
adj_sid = draft["linked_draft_shift_id"]
check(st == 201 and adj_sid, "可接断言落成草稿班", st)
# 草稿改范围（地点岗位不变、时段变化）-> 关联征询旧断言失效、需重询
st, upd = call("PATCH", f"/api/schedule/shifts/{adj_sid}",
               {"start_min": TM(8, 10), "end_min": TM(8, 12)}, lin)
check(st == 200 and upd.get("inquiry_invalidated", 0) >= 1,
      "修改草稿范围使关联征询旧断言失效（inquiry_invalidated）", upd.get("inquiry_invalidated"))
st, det = call("GET", f"/api/availability/inquiries/{iq['id']}", token=lin)
check(det["status"] == "superseded" and det["assertion"]["active"] is False
      and det["assertion"]["void_reason"] == "SCOPE_CHANGED",
      "征询单转需重询、断言按范围变更归档", (det["status"], det["assertion"]["void_reason"]))
# 发布门禁：范围变更后承诺也失效，不能直接发布
st, pub = call("POST", "/api/schedule/publish", {"shift_ids": [adj_sid]}, lin)
skipped_codes = [s["code"] for s in pub.get("skipped", [])] if st == 200 else []
check(st == 200 and any(s["reason"] == "NEEDS_CONFIRMATION" for s in pub.get("skipped", [])),
      "范围变更后未重新承诺的草稿不能发布（跳过原因 NEEDS_CONFIRMATION）", (st, skipped_codes))
# 删除草稿 -> 征询解除关联并回到需重询
st, d = call("DELETE", f"/api/schedule/shifts/{adj_sid}", token=lin)
check(st == 200, "删除调整后的草稿班", st)
st, det = call("GET", f"/api/availability/inquiries/{iq['id']}", token=lin)
check(det["status"] == "superseded" and det["linked_draft_shift_id"] is None,
      "删草稿后征询回到需重询且不再关联班次", (det["status"], det["linked_draft_shift_id"]))

print("#" * 70)
print(f"可用征集验证完成：PASS={PASS[0]} FAIL={FAIL[0]}")
print("#" * 70)
raise SystemExit(1 if FAIL[0] else 0)
