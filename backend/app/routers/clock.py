"""公司时钟路由：查询与推进（演示用可推进公司时钟）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from .. import services
from ..deps import current_employee, get_conn, require_roles
from ..schemas import ClockAdvanceIn, ClockSetIn

router = APIRouter(prefix="/api/clock", tags=["clock"])


@router.get("")
def get_clock(conn=Depends(get_conn), emp=Depends(current_employee)):
    return services.clock_state(conn)


@router.post("/advance")
def advance(body: ClockAdvanceIn, conn=Depends(get_conn), emp=Depends(current_employee)):
    if body.minutes is None and body.hours is None and body.days is None:
        raise services.error(422, "NO_DELTA", "请提供 minutes/hours/days 之一")
    services.advance_clock(conn, minutes=body.minutes or 0, hours=body.hours or 0, days=body.days or 0)
    conn.commit()
    return services.clock_state(conn)


@router.post("/set")
def set_clock(body: ClockSetIn, conn=Depends(get_conn), emp=Depends(require_roles("scheduler", "supervisor"))):
    services.set_now(conn, body.now_min)
    conn.commit()
    return services.clock_state(conn)
