"""现场接班：当日看板、接班签到、现场负责人确认交接、在岗列表。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from .. import services
from ..deps import current_employee, get_conn, require_roles
from ..schemas import CheckinIn

router = APIRouter(prefix="/api/site", tags=["site"])


@router.get("/board")
def board(day: int | None = Query(default=None, ge=0, le=60),
          conn=Depends(get_conn), emp=Depends(current_employee)):
    return services.board_for_day(conn, day)


@router.post("/checkin")
def checkin(body: CheckinIn, conn=Depends(get_conn), emp=Depends(current_employee)):
    result = services.checkin(conn, emp, body.shift_id)
    conn.commit()
    return result


@router.post("/confirm")
def confirm(body: CheckinIn, conn=Depends(get_conn),
            emp=Depends(require_roles("lead", "supervisor"))):
    result = services.confirm_handover(conn, emp, body.shift_id)
    conn.commit()
    return result


@router.get("/on-duty")
def on_duty(conn=Depends(get_conn), emp=Depends(current_employee)):
    return services.on_duty(conn)
