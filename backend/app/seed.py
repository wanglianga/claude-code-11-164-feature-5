"""虚构门店种子数据。

演示周锚点：2026-12-07（周一）00:00 = 坐标 0；公司时钟初始为周一 08:00（480）。
人员用 A/B/C/D/E/F 代号命名，所有账号密码均为 demo1234。

班表设计（坐标见 timeutil.at）：
- A 周一 W1-MON-A（09-17 收银 8h）与 B 周一 W1-MON-B（13-21 后厨 8h）等长互换（剧本 R1）；
- A 周五 W1-FRI-A（09-17 收银）与 C 周五 W1-FRI-C（10-18 理货）等长互换（剧本 R2）；
- D 的 W1-TUE-NIGHT-D（周二22:00→周三06:00 跨午夜）与 W1-WED-EVE-D（周三16:00→周四00:00）
  间隔恰好 600 分钟（10 小时边界，合法）；
- E 的 W1-SUN-CROSS-E（周日22:00→周一06:00）跨公司周，周0 相交 120 分钟、周1 相交 360 分钟，
  E 周0 合计恰好 2400 分钟（40h 边界）；
- F 的 W1-EXPIRE-F（周二22:00→周三06:00 是草稿，F 的后厨技能周三 02:00（坐标3000）到期，
  资格在班中失效，用于演示岗位技能覆盖；
- F 的 W1-F-MON-K（周一10-14 后厨）被 [0,3000) 技能完整覆盖，用于单向代班+技能证据终判。
"""
from __future__ import annotations

import sqlite3

from .db import hash_password, new_id
from .serializers import json_dumps, scope_hash
from .timeutil import at

DEMO_PASSWORD = "demo1234"

# (id, 工号, 姓名, 角色)
EMPLOYEES = [
    ("emp-lin", "S001", "林知夏", "scheduler"),
    ("emp-zhou", "S002", "周砚", "supervisor"),
    ("emp-chen", "S003", "陈岸", "lead"),
    ("emp-a", "S101", "沈一（A）", "employee"),
    ("emp-b", "S102", "韩二（B）", "employee"),
    ("emp-c", "S103", "楚三（C）", "employee"),
    ("emp-d", "S104", "孟四（D）", "employee"),
    ("emp-e", "S105", "许五（E）", "employee"),
    ("emp-f", "S106", "赵六（F）", "employee"),
    ("emp-g", "S107", "钱七（G·备用）", "employee"),
    ("emp-h", "S108", "孙八（H·备用）", "employee"),
]

STORE = ("store-1", "星桥社区店", "XQ-01", "虚构市星桥区梧桐路 17 号",
         "本门店、人员、班表均为虚构教学数据；规则为题目自定义，不代表真实劳动法规。")
# 第二门店：用于“同一员工跨双店候选征询”演示（断言范围指纹含门店，换店必须重新征询）。
STORE_2 = ("store-2", "星桥邻里店", "XQ-02", "虚构市星桥区枫林巷 8 号",
           "虚构第二门店；同岗位在不同门店是不同的征询范围。")

POSTS = [
    ("post-cash", "store-1", "CASH", "收银岗"),
    ("post-kitchen", "store-1", "KITCHEN", "后厨岗"),
    ("post-floor", "store-1", "FLOOR", "理货岗"),
    ("post-lead", "store-1", "LEAD", "值班主管岗"),
    ("post-cash-2", "store-2", "CASH", "收银岗"),
    ("post-kitchen-2", "store-2", "KITCHEN", "后厨岗"),
    ("post-floor-2", "store-2", "FLOOR", "理货岗"),
]

# (employee_id, post_id, valid_from, valid_to or None, note)
SKILLS = [
    ("emp-a", "post-cash", 0, None, "全周有效"),
    ("emp-a", "post-kitchen", 0, None, "全周有效"),
    ("emp-a", "post-floor", 0, None, "全周有效（周五换班需要）"),
    ("emp-b", "post-cash", 0, None, "全周有效"),
    ("emp-b", "post-kitchen", 0, None, "全周有效"),
    ("emp-c", "post-cash", 0, None, "全周有效"),
    ("emp-c", "post-floor", 0, None, "全周有效"),
    ("emp-d", "post-cash", 0, None, "全周有效"),
    ("emp-d", "post-kitchen", 0, None, "全周有效（跨午夜夜班）"),
    ("emp-d", "post-floor", 0, None, "全周有效"),
    ("emp-e", "post-cash", 0, None, "全周有效"),
    ("emp-e", "post-floor", 0, None, "全周有效"),
    ("emp-f", "post-cash", 0, None, "全周有效"),
    ("emp-f", "post-floor", 0, None, "全周有效"),
    ("emp-f", "post-kitchen", 0, at(2, 2), "后厨资格周三 02:00 到期（中途到期演示）"),
    ("emp-g", "post-cash", 0, None, "备用员工，全岗位有效"),
    ("emp-g", "post-kitchen", 0, None, "备用员工，全岗位有效"),
    ("emp-g", "post-floor", 0, None, "备用员工，全岗位有效"),
    ("emp-h", "post-cash", 0, None, "备用员工，全岗位有效"),
    ("emp-h", "post-kitchen", 0, None, "备用员工，全岗位有效"),
    ("emp-h", "post-floor", 0, None, "备用员工，全岗位有效"),
    ("emp-chen", "post-lead", 0, None, "现场负责人"),
    ("emp-chen", "post-floor", 0, None, "全周有效"),
    ("emp-zhou", "post-lead", 0, None, "主管"),
    ("emp-lin", "post-lead", 0, None, "排班员"),
    # 第二门店技能：A/G/H 可被征询跨店候选（指纹含门店，换店须重新征询）
    ("emp-a", "post-cash-2", 0, None, "邻里店收银，全周有效"),
    ("emp-a", "post-floor-2", 0, None, "邻里店理货，全周有效"),
    ("emp-g", "post-cash-2", 0, None, "备用员工，邻里店全岗位"),
    ("emp-g", "post-kitchen-2", 0, at(9, 12), "邻里店后厨资格将在第 1 周周三 12:00 到期（资格将到期演示）"),
    ("emp-g", "post-floor-2", 0, None, "备用员工，邻里店全岗位"),
    ("emp-h", "post-cash-2", 0, None, "备用员工，邻里店全岗位"),
    ("emp-h", "post-kitchen-2", 0, None, "备用员工，邻里店全岗位"),
    ("emp-h", "post-floor-2", 0, None, "备用员工，邻里店全岗位"),
]

# (id, code, employee_id, post_id, start, end, status)
SHIFTS = [
    # A：周一至周五各 8h，周合计 2400（40h）
    ("sh-mon-a", "W1-MON-A", "emp-a", "post-cash", at(0, 9), at(0, 17), "published"),
    ("sh-tue-a", "W1-TUE-A", "emp-a", "post-cash", at(1, 12), at(1, 20), "published"),
    ("sh-wed-a", "W1-WED-A", "emp-a", "post-cash", at(2, 9), at(2, 17), "published"),
    ("sh-thu-a", "W1-THU-A", "emp-a", "post-cash", at(3, 13), at(3, 21), "published"),
    ("sh-fri-a", "W1-FRI-A", "emp-a", "post-cash", at(4, 9), at(4, 17), "published"),
    # B：周一后厨 13-21；周二 07-15 与周一班末间隔恰好 600 分钟
    ("sh-mon-b", "W1-MON-B", "emp-b", "post-kitchen", at(0, 13), at(0, 21), "published"),
    ("sh-tue-b", "W1-TUE-B", "emp-b", "post-kitchen", at(1, 7), at(1, 15), "published"),
    ("sh-wed-b", "W1-WED-B", "emp-b", "post-cash", at(2, 10), at(2, 18), "published"),
    ("sh-thu-b", "W1-THU-B", "emp-b", "post-kitchen", at(3, 12), at(3, 20), "published"),
    ("sh-sat-b", "W1-SAT-B", "emp-b", "post-kitchen", at(5, 9), at(5, 17), "published"),
    # C
    ("sh-mon-c", "W1-MON-C", "emp-c", "post-floor", at(0, 8), at(0, 16), "published"),
    ("sh-tue-c", "W1-TUE-C", "emp-c", "post-floor", at(1, 8), at(1, 16), "published"),
    ("sh-wed-c", "W1-WED-C", "emp-c", "post-cash", at(2, 9), at(2, 17), "published"),
    ("sh-thu-c", "W1-THU-C", "emp-c", "post-floor", at(3, 8), at(3, 16), "published"),
    ("sh-fri-c", "W1-FRI-C", "emp-c", "post-floor", at(4, 10), at(4, 18), "published"),
    # D：跨午夜夜班 + 恰好 10h 休息的晚班
    ("sh-tue-night-d", "W1-TUE-NIGHT-D", "emp-d", "post-kitchen", at(1, 22), at(2, 6), "published"),
    ("sh-wed-eve-d", "W1-WED-EVE-D", "emp-d", "post-floor", at(2, 16), at(3, 0), "published"),
    # E：跨周班，周0 合计恰好 40h
    ("sh-mon-e", "W1-MON-E", "emp-e", "post-cash", at(0, 9), at(0, 17), "published"),
    ("sh-tue-e", "W1-TUE-E", "emp-e", "post-cash", at(1, 9), at(1, 17), "published"),
    ("sh-wed-e", "W1-WED-E", "emp-e", "post-cash", at(2, 9), at(2, 17), "published"),
    ("sh-thu-e", "W1-THU-E", "emp-e", "post-cash", at(3, 9), at(3, 17), "published"),
    ("sh-fri-e-short", "W1-FRI-E-SHORT", "emp-e", "post-cash", at(4, 10), at(4, 16), "published"),
    ("sh-sun-cross-e", "W1-SUN-CROSS-E", "emp-e", "post-cash", at(6, 22), at(7, 6), "published"),
    ("sh-mon-w2-e", "W2-MON-E", "emp-e", "post-cash", at(7, 16), at(7, 24), "published"),
    # F：周一短班（技能完整覆盖）；周二跨午夜草稿（技能中途到期）
    ("sh-f-mon-k", "W1-F-MON-K", "emp-f", "post-kitchen", at(0, 10), at(0, 14), "published"),
    ("sh-expire-f", "W1-EXPIRE-F", "emp-f", "post-kitchen", at(1, 22), at(2, 6), "draft"),
]

SEED_CLOCK_MIN = at(0, 8, 0)  # 周一 08:00


def seed_all(conn: sqlite3.Connection) -> None:
    """向已建表的空库写入种子数据。调用方负责事务提交。"""
    # 哈希串自包含盐与迭代参数，登录校验直接解析
    pw_hash = hash_password(DEMO_PASSWORD)
    salt = pw_hash.split("$")[2]
    for emp_id, no, name, role in EMPLOYEES:
        conn.execute(
            "INSERT INTO employees(id, employee_no, name, role, password_hash, password_salt) "
            "VALUES(?,?,?,?,?,?)",
            (emp_id, no, name, role, pw_hash, salt),
        )
    conn.execute("INSERT INTO stores(id,name,code,address,note) VALUES(?,?,?,?,?)", STORE)
    conn.execute("INSERT INTO stores(id,name,code,address,note) VALUES(?,?,?,?,?)", STORE_2)
    for pid, sid, code, name in POSTS:
        conn.execute("INSERT INTO posts(id,store_id,code,name) VALUES(?,?,?,?)", (pid, sid, code, name))
    for i, (eid, pid, vf, vt, note) in enumerate(SKILLS):
        conn.execute(
            "INSERT INTO skills(id,employee_id,post_id,valid_from_min,valid_to_min,note,created_clock_min) "
            "VALUES(?,?,?,?,?,?,?)",
            (f"sk-{i+1:02d}", eid, pid, vf, vt, note, 0),
        )
    for sid, code, eid, pid, s, e, status in SHIFTS:
        conn.execute(
            "INSERT INTO shifts(id,code,store_id,post_id,assignee_id,start_min,end_min,status,"
            "version,created_clock_min,updated_clock_min) VALUES(?,?,?,?,?,?,?,?,1,?,?)",
            (sid, code, STORE[0], pid, eid, s, e, status, 0, SEED_CLOCK_MIN),
        )
        if status == "published":
            h = scope_hash(STORE[0], pid, s, e)
            conn.execute(
                "INSERT INTO responsibilities(shift_id,store_id,post_id,assignee_id,start_min,end_min,"
                "source,source_ref,published_clock_min) VALUES(?,?,?,?,?,?, 'seed_publish','seed',?)",
                (sid, STORE[0], pid, eid, s, e, at(0, 7)),
            )
            conn.execute(
                "INSERT INTO commitments(id,shift_id,employee_id,scope_hash,status,source,"
                "confirmed_clock_min) VALUES(?,?,?,?, 'confirmed','manual',?)",
                (f"cmt-{sid}", sid, eid, h, at(0, 7)),
            )
            conn.execute(
                "INSERT INTO assignment_history(id,shift_id,employee_id,old_employee_id,change_type,"
                "ref_type,ref_id,operation_id,clock_min,note) VALUES(?, ?, ?, NULL, 'initial_publish',"
                "'seed','seed','op-seed', ?, '周表首次发布，员工已确认具体岗位时段')",
                (new_id("his-"), sid, eid, at(0, 7)),
            )
    conn.execute("INSERT INTO clock_state(id,now_min) VALUES(1,?)", (SEED_CLOCK_MIN,))
    conn.execute(
        "INSERT INTO audit_events(id,operation_id,clock_min,actor_id,actor_name,type,message,payload_json) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (new_id("ev-"), "op-seed", SEED_CLOCK_MIN, "emp-lin", "林知夏", "system.seed",
         "虚构门店星桥社区店首周班表与人员技能已初始化（演示数据）", "{}"),
    )
    _seed_availability(conn)


def _seed_availability(conn: sqlite3.Connection) -> None:
    """第 1 个公司周（坐标 10080 起）的可用声明与私人事项种子。

    私人事项标题/详情只在员工本人接口出现；主管侧种子只含允许区间。
    """
    week1 = 1
    w1_start = week1 * 10080
    # A：允许周二 09-13、周四 13-17、周五 22:00→周六 06:00（跨午夜）
    a_windows = [(at(8, 9), at(8, 13)), (at(10, 13), at(10, 17)),
                 (at(11, 22), at(12, 6))]
    # G：仅允许周四 13-17
    g_windows = [(at(10, 13), at(10, 17))]
    for emp_id, windows in (("emp-a", a_windows), ("emp-g", g_windows)):
        sid = f"st-seed-{emp_id}"
        conn.execute(
            "INSERT INTO availability_statements(id,employee_id,week_index,status,note,"
            "submitted_clock_min) VALUES(?,?,?, 'active','',?)",
            (sid, emp_id, week1, SEED_CLOCK_MIN))
        for seq, (s, e) in enumerate(windows):
            conn.execute(
                "INSERT INTO availability_windows(id,statement_id,employee_id,week_index,"
                "start_min,end_min,seq) VALUES(?,?,?,?,?,?,?)",
                (f"aw-seed-{emp_id}-{seq}", sid, emp_id, week1, s, e, seq))
    # A 的私人不可排事项（主管接口永不返回这些行）
    private_rows = [
        ("emp-a", "家人复诊陪同", "周三上午需陪同家人复诊（详情仅本人可见）", at(9, 9), at(9, 12)),
        ("emp-a", "晚间课程", "周五晚课程，结课后续安排", at(11, 18), at(11, 21)),
        ("emp-g", "家事处理", "周四上午私人安排", at(10, 8), at(10, 12)),
    ]
    for i, (emp_id, title, detail, s, e) in enumerate(private_rows):
        conn.execute(
            "INSERT INTO private_events(id,employee_id,week_index,title,detail_text,start_min,end_min,"
            "created_clock_min,updated_clock_min) VALUES(?,?,?,?,?,?,?,?,?)",
            (f"pe-seed-{i+1}", emp_id, week1, title, detail, s, e, SEED_CLOCK_MIN, SEED_CLOCK_MIN))
    conn.execute(
        "INSERT INTO audit_events(id,operation_id,clock_min,actor_id,actor_name,type,message,payload_json) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (new_id("ev-"), "op-seed", SEED_CLOCK_MIN, None, "系统", "availability.seed",
         "第 1 周可用声明种子已写入：员工允许区间对主管可见，私人事项仅本人可见",
         json_dumps({"week_index": week1, "week_start_min": w1_start})),
    )
