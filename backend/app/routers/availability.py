"""新周可用时间征集路由（断言协议）。

- /api/availability/me/**：员工本人受限页面（私人事项、可用声明、收到的征询、本人断言）；
- /api/availability/staff/**：排班员/主管侧（只含允许区间与断言，绝无私人事项与备注）；
- /api/availability/inquiries/**：逐班征询的发起、答复、关闭、关联草稿。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from .. import availability as av
from ..deps import current_employee, get_conn, require_roles
from ..schemas import (
    AssertionIn, AvailabilityStatementIn, InquiryIn, PrivateEventIn, PrivateEventUpdateIn,
    WithdrawStatementIn,
)

router = APIRouter(prefix="/api/availability", tags=["availability"])

staff_roles = ("scheduler", "supervisor")


# ================================================================ 员工本人

@router.get("/me/week/{week_index}")
def my_week(week_index: int, conn=Depends(get_conn), emp=Depends(current_employee)):
    return av.my_availability_page(conn, emp, week_index)


@router.post("/me/private-events", status_code=201)
def create_private_event(body: PrivateEventIn, conn=Depends(get_conn),
                         emp=Depends(current_employee)):
    result = av.create_private_event(conn, emp, body.model_dump())
    conn.commit()
    return result


@router.patch("/me/private-events/{event_id}")
def update_private_event(event_id: str, body: PrivateEventUpdateIn, conn=Depends(get_conn),
                         emp=Depends(current_employee)):
    result = av.update_private_event(conn, emp, event_id, body.model_dump(exclude_unset=True))
    conn.commit()
    return result


@router.delete("/me/private-events/{event_id}")
def delete_private_event(event_id: str, conn=Depends(get_conn),
                         emp=Depends(current_employee)):
    result = av.delete_private_event(conn, emp, event_id)
    conn.commit()
    return result


@router.post("/me/statements")
def submit_statement(body: AvailabilityStatementIn, conn=Depends(get_conn),
                     emp=Depends(current_employee)):
    result = av.submit_statement(conn, emp, body.model_dump())
    conn.commit()
    return result


@router.post("/me/statements/{week_index}/withdraw")
def withdraw_statement(week_index: int, body: WithdrawStatementIn, conn=Depends(get_conn),
                       emp=Depends(current_employee)):
    result = av.withdraw_statement(conn, emp, week_index, body.note)
    conn.commit()
    return result


@router.post("/inquiries/{inquiry_id}/reply")
def reply_inquiry(inquiry_id: str, body: AssertionIn, conn=Depends(get_conn),
                  emp=Depends(current_employee)):
    result = av.reply_inquiry(conn, emp, inquiry_id, body.decision, body.note)
    conn.commit()
    return result


# ================================================================ 排班员 / 主管侧

@router.get("/staff/week/{week_index}")
def staff_week(week_index: int, conn=Depends(get_conn),
               emp=Depends(require_roles(*staff_roles))):
    return av.staff_board(conn, week_index)


@router.get("/inquiries")
def list_inquiries(week: int | None = Query(default=None, ge=0, le=20),
                   conn=Depends(get_conn), emp=Depends(current_employee)):
    av.sweep_expired(conn)
    conn.commit()  # 过期扫描的落盘由请求级连接提交
    return av.list_inquiries(conn, week, viewer=emp)


@router.get("/inquiries/{inquiry_id}")
def get_inquiry(inquiry_id: str, conn=Depends(get_conn), emp=Depends(current_employee)):
    av.sweep_expired(conn)
    conn.commit()
    return av.inquiry_detail(conn, inquiry_id, viewer=emp)


@router.post("/inquiries", status_code=201)
def create_inquiry(body: InquiryIn, conn=Depends(get_conn),
                   emp=Depends(require_roles(*staff_roles))):
    result = av.create_inquiry(conn, emp, body.model_dump())
    conn.commit()
    return result


@router.post("/inquiries/{inquiry_id}/close")
def close_inquiry(inquiry_id: str, body: WithdrawStatementIn, conn=Depends(get_conn),
                  emp=Depends(require_roles(*staff_roles))):
    result = av.close_inquiry(conn, emp, inquiry_id, body.note)
    conn.commit()
    return result


@router.post("/inquiries/{inquiry_id}/link-draft/{shift_id}")
def link_draft(inquiry_id: str, shift_id: str, conn=Depends(get_conn),
               emp=Depends(require_roles(*staff_roles))):
    result = av.link_draft_shift(conn, emp, inquiry_id, shift_id)
    conn.commit()
    return result


@router.post("/inquiries/{inquiry_id}/to-draft", status_code=201)
def inquiry_to_draft(inquiry_id: str, conn=Depends(get_conn),
                     emp=Depends(require_roles("scheduler"))):
    result = av.inquiry_to_draft_shift(conn, emp, inquiry_id)
    conn.commit()
    return result


@router.get("/publish-diff/{week_index}")
def publish_diff(week_index: int, conn=Depends(get_conn),
                 emp=Depends(require_roles(*staff_roles))):
    return av.publish_diff(conn, week_index)


# ================================================================ 账号关闭/启用（重放防护演示）

@router.post("/admin/employees/{employee_id}/active")
def set_active(employee_id: str, body: dict, conn=Depends(get_conn),
               emp=Depends(require_roles("scheduler"))):
    result = av.set_employee_active(conn, emp, employee_id, bool(body.get("active")))
    conn.commit()
    return result
